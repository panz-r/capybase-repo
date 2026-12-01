"""M9 / SA8 (S29-313f, M9-F + M9-Q): CHEAP GENERATED PROBES + THE
INFORMATION-GAIN RANKING — generators around the CHANGED surface,
executed against all four versions, ranked deterministically
FIRST; never whole-project random testing.

(THE MODULE NAME: the registration says "probes.py", but the
calibration subsystem has owned that name since its own arc —
the M9 family prefix resolves it, as semantic_assurance did.)

THE DOCTRINE (the registration's, verbatim in spirit): probes
come from DECLARED surface material only — the existing test
literals, the branches' own added cases, the changed parameters,
enum members, constants, the boundary ladder per parameter kind,
historical failure inputs, and the type constraints. Nothing is
randomly sampled; every generated input carries its ORIGIN (the
generator kind and the detail), so the audit can always answer
"why did this probe run".

PROBES ARE DATA: a ProbeSpec is the serializable argv + the
input value + the metadata — execution stays with the executor
(SA1's run_behavior_probe against S/R/T/C). The template carries
``{entity}`` and ``{input}`` placeholders; ``{input}`` is
substituted with the JSON form of the generated value (the same
value space SA6's minimal_input and SA7's shrinker live in).

THE RANKING — five deterministic factors, NAMED and auditable
(the house law: evidence is never a numeric confidence — a
ranking score is an ORDERING heuristic, and its factors ride
beside it so the order is explainable):
  touches_changed_entity      the probe targets the entity this
                              surface describes
  branch_provenance           the input came from one branch's
                              own material (its replay/target
                              provenance)
  differing_control_flow_region  the input reaches a region the
                              branches are known to disagree on
  new_input_class             the class is not already covered
                              by the existing tests
  predicted_to_differ         the generator kind is one whose
                              inputs historically bite (boundary,
                              type constraint, historical
                              failure)
Sort: score descending, generation order as the stable tiebreak —
a pure function of (surface, template, probes), byte-for-byte
reproducible.

v1 SEAMS, DELIBERATE: single-entity ranking (a multi-surface
round merges at the caller); the boundary ladder covers
str/int/float/list (an unknown primary_type yields no boundary
probes — recorded, not guessed); enum members and constants are
declared by the surface, not mined here.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

#: the eight generator kinds (the registration's list, verbatim)
KIND_TEST_LITERAL = "existing_test_literal"
KIND_BRANCH_CASE = "branch_added_case"
KIND_PARAMETER = "parameter"
KIND_ENUM_MEMBER = "enum_member"
KIND_CONSTANT = "constant"
KIND_BOUNDARY = "boundary"
KIND_HISTORICAL = "historical_failure_input"
KIND_TYPE_CONSTRAINT = "type_constraint"
#: M9-P: the model proposed the INPUT; the system executed and
#: classified. NOT in _PREDICTED_TO_DIFFER — the model's guess
#: is not a prediction of evidence (the M9-T ladder:
#: MODEL_PROPOSED_PROBE is not authoritative until executed,
#: and once executed the witness is DIRECT behavioral evidence
#: regardless of who proposed the input).
KIND_MODEL_PROPOSED = "model_proposed"
#: M9/SA21: the step's own conflicted file, run as an
#: import-time probe (the file executing IS the behavior being
#: compared). NOT predicted-to-differ on its origin alone.
KIND_LIVE_SURFACE = "live_surface"

#: M9/L0 (S29-347): a probe whose input is an EXISTING TEST
#: discovered by SA4 over the step's own four trees — the test
#: FILE run as the probe (its body EXECUTES, not just imports).
#: NOT predicted-to-differ on its origin alone (the S29-338c
#: law: the origin is provenance, not prediction)
KIND_DISCOVERED_TEST = "discovered_existing_test"

#: the generator kinds whose inputs are predicted to differ
#: (the ranking's fifth factor): boundaries are where behavior
#: changes bite, type constraints are where adapters guess, and
#: a historical failure input already differed once
_PREDICTED_TO_DIFFER = frozenset({
    KIND_BOUNDARY, KIND_TYPE_CONSTRAINT, KIND_HISTORICAL,
})

#: the five factors and their weights — the ordering heuristic,
#: documented and fixed; the factors themselves ride every rank
FACTOR_WEIGHTS = {
    "touches_changed_entity": 16,
    "branch_provenance": 8,
    "differing_control_flow_region": 4,
    "new_input_class": 2,
    "predicted_to_differ": 1,
}

#: the boundary ladder per parameter kind (value, label)
_BOUNDARY_LADDERS = {
    "str": (("", "empty_string"), ("x", "minimal_string"),
            ("\u00fcn\u00efcode", "unicode_string"),
            ("x" * 4096, "long_string")),
    "int": ((0, "zero"), (-1, "negative_one"), (1, "one"),
            (2 ** 31 - 1, "int32_max"), (-2 ** 31, "int32_min")),
    "float": ((0.0, "zero_float"), (-0.5, "negative_float"),
              (1e308, "huge_float")),
    "list": (([], "empty_list"), ([0], "singleton_list")),
}

#: the type-confusion values per kind (beyond the universal
#: None) — what a caller passing the wrong type looks like
_TYPE_CONSTRAINTS = {
    "str": (0, []),
    "int": ("0", []),
    "float": ("0", 0),
    "list": ({}, "x"),
}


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
    # by default (illegal in RFC 8259), and _build_spec serializes
    # the value into the probe command where a bare NaN token
    # breaks every strict parser downstream
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError(
            f"probe {what} must be a JSON value, got "
            f"{type(value).__name__}: {value!r}")
    return value


@dataclass(frozen=True)
class GeneratedInput:
    """One generated input value with its provenance: the class
    (the ranking's diversity axis), the generator kind, the
    branch provenance when the input came from a branch's own
    material, the control-flow region it is known to reach, and
    a free-text detail for the audit."""

    value: object                 # a JSON value
    input_class: str
    origin_kind: str
    provenance: str = ""          # "replay" | "target" | ""
    region: str = ""              # a changed-region label
    detail: str = ""

    def __post_init__(self) -> None:
        _require_str(self.input_class, "input_class")
        _require_str(self.origin_kind, "origin_kind")
        _require_str(self.provenance, "provenance")
        _require_str(self.region, "region")
        _require_str(self.detail, "detail")
        _jsonable(self.value, "input value")

    def to_dict(self) -> dict:
        return {
            "value": self.value,
            "input_class": self.input_class,
            "origin_kind": self.origin_kind,
            "provenance": self.provenance,
            "region": self.region,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GeneratedInput":
        if not isinstance(d, dict):
            raise ValueError(
                f"probe input must be a dict, got "
                f"{type(d).__name__}")
        # RR35-12: the twin seat's own law (ProbeSpec.from_dict,
        # below): the value axis is REQUIRED — a truncated store dict
        # must not silently fabricate a null input under a borrowed
        # class label (the SA6 lesson).
        if "value" not in d:
            raise ValueError(
                "a truncated entry is garbled, not defaulted: "
                "probe input carries no 'value'")
        return cls(
            value=_jsonable(d.get("value"), "input value"),
            input_class=_require_str(d.get("input_class", ""),
                                     "input_class"),
            origin_kind=_require_str(d.get("origin_kind", ""),
                                     "origin_kind"),
            provenance=_require_str(d.get("provenance", ""),
                                    "provenance"),
            region=_require_str(d.get("region", ""), "region"),
            detail=_require_str(d.get("detail", ""), "detail"),
        )


@dataclass(frozen=True)
class ParameterSpec:
    """One changed parameter: its name, its kind (the boundary
    ladder's axis), and declared example values."""

    name: str
    kind: str
    examples: tuple = ()          # JSON values

    def __post_init__(self) -> None:
        _require_str(self.name, "parameter name")
        _require_str(self.kind, "parameter kind")
        for example in self.examples:
            _jsonable(example,
                      f"parameter {self.name!r} example")

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind,
                "examples": list(self.examples)}

    @classmethod
    def from_dict(cls, d: dict) -> "ParameterSpec":
        if not isinstance(d, dict):
            raise ValueError(
                f"probe parameter must be a dict, got "
                f"{type(d).__name__}")
        return cls(name=_require_str(d.get("name", ""), "name"),
                   kind=_require_str(d.get("kind", ""), "kind"),
                   examples=tuple(
                       _jsonable(x, "parameter example")
                       for x in d.get("examples", [])))


@dataclass(frozen=True)
class ChangedSurface:
    """The declared changed surface the generators draw from:
    the entity, its primary parameter kind, the branches' own
    material, and the ranking's reference sets (the regions the
    branches disagree on, the input classes the existing tests
    already cover)."""

    entity: str
    primary_type: str = "str"
    parameters: tuple = ()        # ParameterSpec
    enum_members: tuple = ()      # str
    constants: tuple = ()         # JSON values
    test_literals: tuple = ()     # GeneratedInput
    branch_cases: tuple = ()      # GeneratedInput (provenance set)
    historical_inputs: tuple = () # GeneratedInput
    changed_regions: tuple = ()   # str labels
    covered_classes: tuple = ()   # input classes already tested

    def __post_init__(self) -> None:
        _require_str(self.entity, "surface entity")
        _require_str(self.primary_type, "surface primary_type")
        for what in ("enum_members", "changed_regions",
                     "covered_classes"):
            values = getattr(self, what)
            if not isinstance(values, tuple):
                raise ValueError(
                    f"probe surface {what} must be a tuple, got "
                    f"{type(values).__name__}")
            for item in values:
                _require_str(item, f"surface {what} entry")
        for value in self.constants:
            _jsonable(value, "surface constant")
        for spec in self.parameters:
            if not isinstance(spec, ParameterSpec):
                raise ValueError(
                    "probe surface parameters must be "
                    f"ParameterSpec, got {type(spec).__name__}")
        for what in ("test_literals", "branch_cases",
                     "historical_inputs"):
            for item in getattr(self, what):
                if not isinstance(item, GeneratedInput):
                    raise ValueError(
                        f"probe surface {what} must contain "
                        f"GeneratedInput, got "
                        f"{type(item).__name__}")

    def to_dict(self) -> dict:
        return {
            "entity": self.entity,
            "primary_type": self.primary_type,
            "parameters": [p.to_dict() for p in self.parameters],
            "enum_members": list(self.enum_members),
            "constants": list(self.constants),
            "test_literals": [x.to_dict()
                              for x in self.test_literals],
            "branch_cases": [x.to_dict()
                             for x in self.branch_cases],
            "historical_inputs": [x.to_dict()
                                  for x in self.historical_inputs],
            "changed_regions": list(self.changed_regions),
            "covered_classes": list(self.covered_classes),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ChangedSurface":
        if not isinstance(d, dict):
            raise ValueError(
                f"probe surface must be a dict, got "
                f"{type(d).__name__}")
        return cls(
            entity=_require_str(d.get("entity", ""), "entity"),
            primary_type=_require_str(
                d.get("primary_type", "str"), "primary_type"),
            parameters=tuple(ParameterSpec.from_dict(x)
                             for x in d.get("parameters", [])),
            enum_members=_require_str_tuple(
                d.get("enum_members", []), "enum_members"),
            constants=tuple(
                _jsonable(x, "surface constant")
                for x in d.get("constants", [])),
            test_literals=tuple(
                GeneratedInput.from_dict(x)
                for x in d.get("test_literals", [])),
            branch_cases=tuple(
                GeneratedInput.from_dict(x)
                for x in d.get("branch_cases", [])),
            historical_inputs=tuple(
                GeneratedInput.from_dict(x)
                for x in d.get("historical_inputs", [])),
            changed_regions=_require_str_tuple(
                d.get("changed_regions", []), "changed_regions"),
            covered_classes=_require_str_tuple(
                d.get("covered_classes", []), "covered_classes"),
        )


@dataclass(frozen=True)
class ProbeSpec:
    """One probe as DATA: the final argv (template substituted),
    the input value it feeds, and the metadata the ranking and
    the audit read. Execution is the executor's."""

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


def _probe_id_for(command: tuple, focus: str,
                  input_class: str) -> str:
    blob = "\x00".join(("\x00".join(command), focus, input_class))
    from capybase.carrier import carrier_key
    return "pr-" + hashlib.sha256(carrier_key(blob)) \
        .hexdigest()[:16]


#: RR25-23: the simultaneous-substitution pattern ({entity}
#: everywhere, the FIRST {input} only — _build_spec's law)
_PLACEHOLDER_RE = re.compile(r"\{(entity|input)\}")


def _build_spec(surface: ChangedSurface, template, item:
                GeneratedInput) -> ProbeSpec:
    """Substitute the template's ``{entity}`` and ``{input}``
    placeholders with the surface's entity and the JSON form of
    the value — the first ``{input}`` slot only (a template with
    no placeholder yields one fixed command; duplicates collapse
    at the dedup)."""
    rendered = []
    substituted = False
    for part in template.command:
        # RR25-23: ONE simultaneous pass — the sequential
        # replaces re-scanned replaced text, so an entity (or a
        # JSON-serialized value) that itself contains the other
        # placeholder substituted into the WRONG slot
        def _sub(m, _it=[None]):
            nonlocal substituted
            tok = m.group(1)
            if tok == "entity":
                return surface.entity
            if not substituted:
                substituted = True
                return json.dumps(item.value, allow_nan=False)
            return m.group(0)     # later {input} slots stay literal
        rendered.append(_PLACEHOLDER_RE.sub(_sub, part))
    return ProbeSpec(
        probe_id=_probe_id_for(tuple(rendered), surface.entity,
                               item.input_class),
        command=tuple(rendered),
        cwd_rel=template.cwd_rel,
        focus=surface.entity,
        input_value=item.value,
        input_class=item.input_class,
        origin_kind=item.origin_kind,
        provenance=item.provenance,
        region=item.region,
        detail=item.detail,
    )


@dataclass(frozen=True)
class ProbeTemplate:
    """The invocation shape: an argv carrying ``{entity}`` and
    one ``{input}`` placeholder. The producer derives it from
    the language and the entry point; the generators only
    substitute."""

    command: tuple = ()          # tuple[str, ...]
    cwd_rel: str = ""

    def __post_init__(self) -> None:
        for part in self.command:
            _require_str(part, "template command element")


def generate_inputs(surface: ChangedSurface) -> list:
    """Every generated input for the surface, in the canonical
    generator order (test literals, branch cases, parameters,
    enum members, constants, boundaries, historical failures,
    type constraints). A branch case without provenance is a
    mislabeled surface and raises here — the gate before use."""
    out: list = []
    out.extend(surface.test_literals)
    for case in surface.branch_cases:
        if not case.provenance:
            raise ValueError(
                f"branch case {case.detail or case.input_class!r} "
                f"carries no provenance — a branch's own case "
                f"must name its branch")
    out.extend(surface.branch_cases)
    for spec in surface.parameters:
        for example in spec.examples:
            out.append(GeneratedInput(
                value=example,
                input_class=f"param:{spec.kind}",
                origin_kind=KIND_PARAMETER,
                detail=f"parameter {spec.name} ({spec.kind})"))
    for member in surface.enum_members:
        out.append(GeneratedInput(
            value=member, input_class="enum_member",
            origin_kind=KIND_ENUM_MEMBER, detail=member))
    for constant in surface.constants:
        out.append(GeneratedInput(
            value=constant, input_class="constant",
            origin_kind=KIND_CONSTANT,
            detail=repr(constant)[:60]))
    for value, label in _BOUNDARY_LADDERS.get(
            surface.primary_type, ()):
        out.append(GeneratedInput(
            value=value, input_class=f"boundary:{label}",
            origin_kind=KIND_BOUNDARY, detail=label))
    out.extend(surface.historical_inputs)
    out.append(GeneratedInput(
        value=None, input_class="none",
        origin_kind=KIND_TYPE_CONSTRAINT, detail="the null input"))
    for confusion in _TYPE_CONSTRAINTS.get(
            surface.primary_type, ()):
        out.append(GeneratedInput(
            value=confusion,
            input_class="type_constraint",
            origin_kind=KIND_TYPE_CONSTRAINT,
            detail=f"{type(confusion).__name__} for a "
                   f"{surface.primary_type} parameter"))
    return out


def generate_probes(surface: ChangedSurface,
                    template: ProbeTemplate) -> list:
    """Every probe for the surface, deduped by final command
    (RR25-23: the RICHER item wins a collision — provenance, the
    changed region, and predicted-to-differ outrank a bare test
    literal of the same value; duplicates are a fact of
    overlapping surface material, not an error). A pure function
    of (surface, template) — byte-for-byte reproducible, no
    randomness anywhere."""
    seen: set = set()
    out: list = []
    at: dict = {}
    for item in generate_inputs(surface):
        spec = _build_spec(surface, template, item)
        if spec.command in seen:
            # RR25-23: the RICHER item wins, not the first — a
            # branch-added case or historical failure that tests
            # the same VALUE as a plain test literal builds the
            # same command; first-wins kept the bare literal and
            # stripped branch_provenance, the changed region, the
            # new input class, and predicted_to_differ — the
            # probe demoted from top rank to dead last, and a
            # tight top-k budget truncated it out entirely
            idx = at.get(spec.command)
            if idx is not None and _richer(spec, out[idx]):
                out[idx] = spec
            continue
        seen.add(spec.command)
        at[spec.command] = len(out)
        out.append(spec)
    return out


def _richer(a, b) -> bool:
    """Probe a's metadata strictly outranks b's (the collision
    law's ordering): provenance set, region set, input_class
    novelty, predicted-to-differ — lexicographic on the tuple."""
    ra = (bool(a.provenance), bool(a.region),
          bool(a.origin_kind in _PREDICTED_TO_DIFFER))
    rb = (bool(b.provenance), bool(b.region),
          bool(b.origin_kind in _PREDICTED_TO_DIFFER))
    return ra > rb


@dataclass(frozen=True)
class ProbeRank:
    """The named factors that fired (canonical order) and the
    ordering score they sum to — auditable by construction: the
    factors ride beside the number, so the order is always
    explainable."""

    factors: tuple               # tuple[str, ...]
    score: int

    def to_dict(self) -> dict:
        return {"factors": list(self.factors),
                "score": self.score}


def rank_probes(probes, surface: ChangedSurface) -> list:
    """Rank probes against the surface: the five deterministic
    factors, score descending, generation order as the stable
    tiebreak. Returns [(ProbeSpec, ProbeRank)] — a pure function
    of (probes, surface)."""
    ranked = []
    for index, probe in enumerate(probes):
        factors = []
        if probe.focus == surface.entity:
            factors.append("touches_changed_entity")
        if probe.provenance:
            factors.append("branch_provenance")
        if probe.region and probe.region in \
                surface.changed_regions:
            factors.append("differing_control_flow_region")
        if probe.input_class not in surface.covered_classes:
            factors.append("new_input_class")
        if probe.origin_kind in _PREDICTED_TO_DIFFER:
            factors.append("predicted_to_differ")
        score = sum(FACTOR_WEIGHTS[f] for f in factors)
        ranked.append((index, probe,
                       ProbeRank(factors=tuple(factors),
                                 score=score)))
    ranked.sort(key=lambda entry: (-entry[2].score, entry[0]))
    return [(probe, rank) for _, probe, rank in ranked]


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
