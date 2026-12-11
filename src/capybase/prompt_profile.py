"""Prompt-rendering profile: parameterizes how prompt *content* is rendered.

This is the "prompt-content → rendered-prompt" layer. The resolution engine
derives the analytical content (the three conflict sides, obligations,
structural context, few-shot examples) from the conflict unit; the
:class:`PromptProfile` decides how that content is *arranged and framed* in the
final prompt string — the output layout (JSON vs raw fenced code), the history
framing prose, the instruction ordering, and the outline preamble.

The goal (external design) is a layer that is **expressive enough to auto-tailor
through calibration** to whatever model the user is running. A 3B model that
struggles with JSON escaping can switch to the markdown-code layout; a model
that loses the rules in the middle of a long prompt can move them to the top.
The calibration phase (a follow-up commit) selects the best profile per model;
this module ships the data structure + a process-wide active profile + an
env-driven selector so the layouts can be A/B'd immediately.

Design contract (mirrors :mod:`capybase.calibration_profile`):

- Frozen dataclass; :data:`DEFAULT_PROFILE` reproduces today's ``v6`` prompts
  byte-for-byte. Every axis defaults to the current production value, so the
  layer is inert until a caller opts in.
- One process-wide active profile (:func:`active_profile` /
  :func:`set_active_profile`), mirroring the legacy ``_OUTLINE_VARIANT``
  global. :func:`profile_from_env` reads ``CAPYBASE_PROMPT_LAYOUT`` etc. for
  the live eval; the old ``CAPYBASE_PROMPT_VARIANT`` env var is kept as an
  alias for the outline axis.
- :meth:`PromptProfile.tag` produces a short suffix appended to
  ``prompt_version`` so offline eval can attribute outcomes to the framing —
  the seed data for any future prompt-optimization work.
- :meth:`to_dict` / :meth:`from_dict` round-trip, ready for the calibration
  integration (the follow-up commit persists this as a ``prompt`` section on
  :class:`~capybase.calibration_profile.ModelProfile`).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum


class OutputLayout(Enum):
    """How the model emits its merged code + metadata.

    - ``JSON_V6``: today's ``v6`` contract — one ```json fenced object whose
      ``resolved_text`` string holds the merged code (escaped). The default.
    - ``MARKDOWN_CODE``: the merged code as a RAW fenced code block, then a
      small JSON object for the metadata fields. Eliminates the JSON-escaping
      burden that breaks small models on code with embedded quotes / newlines.
    """

    JSON_V6 = "json_v6"
    MARKDOWN_CODE = "markdown_code"


class HistoryFraming(Enum):
    """The prose framing around the commit-history context block.

    - ``UNTRUSTED``: today's "untrusted metadata" warning (the default; the
      block already carries this sentence inside ``context.history_context``).
    - ``NEUTRAL``: a softer "Commit context for intent inference:" header.
    - ``STRIPPED``: no framing prose at all — just the raw commit facts.
    """

    UNTRUSTED = "untrusted"
    NEUTRAL = "neutral"
    STRIPPED = "stripped"


class InstructionPosition(Enum):
    """Where the output contract + critical rules sit in the prompt.

    - ``BOTTOM``: the canonical ``v6`` ordering — rules at the very end (the
      recency bias of an autoregressive model puts them closest to the answer).
    - ``TOP_HEAVY``: contract + rules BEFORE the data payload — tests whether
      stating the constraint first improves faithfulness to the splice contract.
    - ``SANDWICHED``: high-level goals at the top, critical syntax rules at the
      bottom — the data sits between a framing preamble and the hard rules.
    """

    BOTTOM = "bottom"
    TOP_HEAVY = "top_heavy"
    SANDWICHED = "sandwiched"


class OutlineMode(Enum):
    """The outline-first preamble variant (small-model experiment).

    Replaces the legacy process-wide ``_OUTLINE_VARIANT`` int global. ``NONE``
    is the baseline prompt (no outline); ``V1``–``V5`` select the five existing
    outline framings (goal / change-relative / checklist / role / contrast).
    """

    NONE = "none"
    V1 = "v1"
    V2 = "v2"
    V3 = "v3"
    V4 = "v4"
    V5 = "v5"


class RuleEmphasis(Enum):
    """The emphasis/formatting of the critical-rules block.

    - ``PLAIN``: today's text bullets (the default).
    - ``FORMATTED``: uppercase header + bold key terms + tighter bullets. Tests
      whether visual salience helps small/reasoning models follow the output
      contract (feedback §3.1 ``rule_emphasis``).
    """

    PLAIN = "plain"
    FORMATTED = "formatted"


class ConflictSummaryMode(Enum):
    """Which structural-context blocks surface before the conflict sides.

    - ``FULL``: today's behavior — side-intent + structural-context + semantic-
      change blocks (the default).
    - ``INTENT_ONLY``: just the side-intent block (the short "what each side
      did" summary), stripping the heavier AST/semantic blocks.
    - ``NONE``: strip all context blocks; show only the raw sides. Reduces
      context density for models that drown in detail (feedback §3.1
      ``conflict_summary_mode``).
    """

    FULL = "full"
    INTENT_ONLY = "intent_only"
    NONE = "none"


class SideOrdering(Enum):
    """The order the three conflict sides appear in the prompt.

    - ``CURRENT_FIRST``: CURRENT → REPLAYED → BASE (the default; BASE last as
      "for context").
    - ``BASE_FIRST``: BASE → CURRENT → REPLAYED. Some models anchor on the
      first side they see; showing BASE first may reduce bias toward one side
      (feedback §3.1 ``side_ordering``).
    """

    CURRENT_FIRST = "current_first"
    BASE_FIRST = "base_first"


class ParseRepairMode(Enum):
    """Whether the lenient json-repair tier runs on parse failures.

    - ``AUTO_REPAIR``: the default — run json_repair when strict json.loads
      fails (today's behavior). Salvages trailing commas, missing brackets,
      single quotes, stray prose.
    - ``STRICT``: skip the repair tier. Useful for calibration to surface the
      model's TRUE parse-failure rate (without the safety net), or when the
      repair tier produces subtly wrong salvage (feedback §3.2
      ``parse_repair_mode``).
    """

    AUTO_REPAIR = "auto_repair"
    STRICT = "strict"


class RetrySchedule(Enum):
    """The CEGIS re-prompt budget preset.

    - ``STANDARD``: today's default (max_retries_per_unit=2).
    - ``LIGHT``: fewer retries (1) — for models where retries rarely help.
    - ``AGGRESSIVE``: more retries (3) — for models with transient failures
      that a re-prompt can fix (feedback §3.2 ``retry_schedule``).
    """

    STANDARD = "standard"
    LIGHT = "light"
    AGGRESSIVE = "aggressive"


#: The five outline variants that carry a prompt-version tag, in order.
_OUTLINE_TAGGED: tuple[OutlineMode, ...] = (
    OutlineMode.V1, OutlineMode.V2, OutlineMode.V3, OutlineMode.V4, OutlineMode.V5,
)

#: Map from the legacy int variant (1-5) to :class:`OutlineMode`.
_INT_TO_OUTLINE: dict[int, OutlineMode] = {i + 1: m for i, m in enumerate(_OUTLINE_TAGGED)}


@dataclass(frozen=True)
class PromptProfile:
    """The active prompt-rendering configuration.

    Every field defaults to the current production (``v6``) value, so a
    freshly-constructed profile is inert — the rendered prompt is byte-identical
    to today's. Setting any axis to a non-default value activates that rendering
    knob. The profile is read at prompt-build time by the resolution engine and
    at parse time by the response parser (the ``output_layout`` axis drives
    both sides so they stay in sync).
    """

    output_layout: OutputLayout = OutputLayout.JSON_V6
    history_framing: HistoryFraming = HistoryFraming.UNTRUSTED
    instruction_position: InstructionPosition = InstructionPosition.BOTTOM
    outline: OutlineMode = OutlineMode.NONE
    example_limit: int = 2
    rule_emphasis: RuleEmphasis = RuleEmphasis.PLAIN
    conflict_summary_mode: ConflictSummaryMode = ConflictSummaryMode.FULL
    side_ordering: SideOrdering = SideOrdering.CURRENT_FIRST
    parse_repair_mode: ParseRepairMode = ParseRepairMode.AUTO_REPAIR
    retry_schedule: RetrySchedule = RetrySchedule.STANDARD

    def __post_init__(self) -> None:
        # RR26-15: from_dict validated but the two OTHER construction
        # paths bypassed it — a direct PromptProfile(example_limit=-10)
        # or with_variant(output_layout='not_an_enum') injected a
        # negative slice and a non-enum into every prompt build. The
        # invariants now live on the dataclass itself, so all three
        # paths enforce them (from_dict keeps its STRICT, axis-naming
        # messages for dict payloads — this is the last-line door).
        if (isinstance(self.example_limit, bool)
                or not isinstance(self.example_limit, int)
                or self.example_limit < 0):
            raise ValueError(
                f"PromptProfile.example_limit must be a non-negative "
                f"int, got {self.example_limit!r}")
        for name, val, cls in (
            ("output_layout", self.output_layout, OutputLayout),
            ("history_framing", self.history_framing, HistoryFraming),
            ("instruction_position", self.instruction_position,
             InstructionPosition),
            ("outline", self.outline, OutlineMode),
            ("rule_emphasis", self.rule_emphasis, RuleEmphasis),
            ("conflict_summary_mode", self.conflict_summary_mode,
             ConflictSummaryMode),
            ("side_ordering", self.side_ordering, SideOrdering),
            ("parse_repair_mode", self.parse_repair_mode,
             ParseRepairMode),
            ("retry_schedule", self.retry_schedule, RetrySchedule),
        ):
            if not isinstance(val, cls):
                raise ValueError(
                    f"PromptProfile.{name} must be a {cls.__name__} "
                    f"member, got {val!r}")

    # NOTE: this is a FROZEN dataclass. Direct field assignment raises
    # FrozenInstanceError with no hint about the alternative. ALWAYS use
    # with_variant() for creating modified copies — it validates field
    # names and returns a new instance:
    #   WRONG: profile.side_ordering = SideOrdering.BASE_FIRST  # raises
    #   RIGHT: profile = profile.with_variant(side_ordering=SideOrdering.BASE_FIRST)

    def with_variant(self, **overrides) -> "PromptProfile":
        """Return a copy with the given field overrides.

        The profile is a frozen dataclass — direct assignment raises
        FrozenInstanceError. This helper uses dataclasses.replace and
        validates that overrides are known field names (typo-proof).
        Used by the retry ladder (R5) and any future dynamic
        presentation adjustment.

            variant = profile.with_variant(side_ordering=SideOrdering.BASE_FIRST)
        """
        import dataclasses as _dc
        field_names = {f.name for f in _dc.fields(self)}
        unknown = set(overrides) - field_names
        if unknown:
            raise ValueError(
                f"Unknown PromptProfile fields: {unknown}. "
                f"Known: {sorted(field_names)}")
        return _dc.replace(self, **overrides)

    def tag(self) -> str:
        """A short suffix recording the non-default axes, for ``prompt_version``.

        Empty for the baseline (every axis default) so production attribution is
        unchanged. Each non-default axis contributes a short token, joined by
        ``+`` (e.g. ``#md+top``). The suffix is appended to the base prompt
        version string (e.g. ``resolve_text_block.v6#md``) so offline eval can
        attribute outcomes to the framing.
        """
        parts: list[str] = []
        if self.output_layout is OutputLayout.MARKDOWN_CODE:
            parts.append("md")
        if self.history_framing is HistoryFraming.NEUTRAL:
            parts.append("hist-neutral")
        elif self.history_framing is HistoryFraming.STRIPPED:
            parts.append("hist-stripped")
        if self.instruction_position is InstructionPosition.TOP_HEAVY:
            parts.append("top")
        elif self.instruction_position is InstructionPosition.SANDWICHED:
            parts.append("sand")
        if self.outline is not OutlineMode.NONE:
            parts.append(f"outline-{self.outline.value}")
        if self.example_limit != 2:
            parts.append(f"ex{self.example_limit}")
        if self.rule_emphasis is RuleEmphasis.FORMATTED:
            parts.append("rules-bold")
        if self.conflict_summary_mode is ConflictSummaryMode.INTENT_ONLY:
            parts.append("summary-intent")
        elif self.conflict_summary_mode is ConflictSummaryMode.NONE:
            parts.append("summary-none")
        if self.side_ordering is SideOrdering.BASE_FIRST:
            parts.append("base-first")
        if self.parse_repair_mode is ParseRepairMode.STRICT:
            parts.append("strict")
        if self.retry_schedule is not RetrySchedule.STANDARD:
            parts.append(f"retry-{self.retry_schedule.value}")
        return ("#" + "+".join(parts)) if parts else ""

    # --- serialization (ready for the calibration section) ---

    def to_dict(self) -> dict:
        return {
            "output_layout": self.output_layout.value,
            "history_framing": self.history_framing.value,
            "instruction_position": self.instruction_position.value,
            "outline": self.outline.value,
            "example_limit": self.example_limit,
            "rule_emphasis": self.rule_emphasis.value,
            "conflict_summary_mode": self.conflict_summary_mode.value,
            "side_ordering": self.side_ordering.value,
            "parse_repair_mode": self.parse_repair_mode.value,
            "retry_schedule": self.retry_schedule.value,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PromptProfile":
        """Build a profile from a dict. STRICT (user directive 2026-09-02):
        an invalid axis value RAISES ValueError naming the axis — never a
        silent fallback to default. A missing key uses the default (the
        profile need not pin every axis); an UNKNOWN/misspelled axis name
        in the dict is likewise an error (typos must not silently no-op).

        RR19-14: the annotation once said ``dict | None`` while the
        body rejected None — the signature lied. None stays an ERROR
        (the blueprint's silent ``None -> defaults`` would bypass the
        STRICT directive and the calibration loader's completeness
        check — its one production caller guards non-dict BEFORE
        us with its own descriptive message).
        """
        if not isinstance(d, dict):
            raise ValueError(
                f"prompt profile section must be an object, got {type(d).__name__}")

        _known = {
            "output_layout", "history_framing", "instruction_position",
            "outline", "example_limit", "rule_emphasis",
            "conflict_summary_mode", "side_ordering", "parse_repair_mode",
            "retry_schedule",
        }
        _unknown = sorted(set(d) - _known)
        if _unknown:
            raise ValueError(
                f"prompt profile has unknown axis(es) {_unknown!r} — "
                f"known axes: {sorted(_known)}")

        def _enum(EnumCls, key, default):
            raw = d.get(key, default.value)
            # RR26-15: a payload already carrying the right Enum member
            # (a programmatic dict, not a decoded file) used to crash —
            # str(member) is 'Class.MEMBER', not the value. Accept the
            # member verbatim. A member of the WRONG class still takes
            # the str() path and refuses: coercing through its .value
            # would smuggle across classes where values collide
            # ('none' is both OutlineMode.NONE and
            # ConflictSummaryMode.NONE).
            if isinstance(raw, EnumCls):
                return raw
            try:
                return EnumCls(str(raw))
            except ValueError:
                valid = [e.value for e in EnumCls]
                raise ValueError(
                    f"prompt profile axis {key!r} has invalid value "
                    f"{raw!r} — valid: {valid}") from None

        try:
            raw_limit = d.get("example_limit", 2)
            # RR22-34: bool IS an int in Python — int(True) silently
            # became 1 (a schema violation accepted, every prompt
            # degraded to a single example with no error named).
            if isinstance(raw_limit, bool):
                raise ValueError(
                    "booleans are not valid integer limits")
            # RR40-39: the bool wall stopped one type short of the
            # coercion family — int() also accepts floats and numeric
            # strings, and a hand-edited profile's 2.5 silently became
            # 2, a quoted "3" became 3, against this door's own law
            # ("an invalid axis value RAISES naming the axis — never a
            # silent fallback"). The value must BE an exact integer.
            if not isinstance(raw_limit, int):
                raise ValueError(
                    "example_limit must be an integer, got "
                    f"{type(raw_limit).__name__}")
            example_limit = int(raw_limit)
        except (TypeError, ValueError):
            raise ValueError(
                f"prompt profile axis 'example_limit' has invalid value "
                f"{d.get('example_limit')!r} — must be a non-negative "
                f"integer") from None
        if example_limit < 0:
            raise ValueError(
                f"prompt profile axis 'example_limit' must be >= 0, "
                f"got {example_limit}")
        return cls(
            output_layout=_enum(OutputLayout, "output_layout", OutputLayout.JSON_V6),
            history_framing=_enum(HistoryFraming, "history_framing", HistoryFraming.UNTRUSTED),
            instruction_position=_enum(InstructionPosition, "instruction_position", InstructionPosition.BOTTOM),
            outline=_enum(OutlineMode, "outline", OutlineMode.NONE),
            example_limit=example_limit,
            rule_emphasis=_enum(RuleEmphasis, "rule_emphasis", RuleEmphasis.PLAIN),
            conflict_summary_mode=_enum(ConflictSummaryMode, "conflict_summary_mode", ConflictSummaryMode.FULL),
            side_ordering=_enum(SideOrdering, "side_ordering", SideOrdering.CURRENT_FIRST),
            parse_repair_mode=_enum(ParseRepairMode, "parse_repair_mode", ParseRepairMode.AUTO_REPAIR),
            retry_schedule=_enum(RetrySchedule, "retry_schedule", RetrySchedule.STANDARD),
        )


#: The baseline profile — reproduces today's ``v6`` prompts byte-for-byte.
DEFAULT_PROFILE = PromptProfile()


# ---------------------------------------------------------------------------
# Process-wide active profile
# ---------------------------------------------------------------------------

#: The active profile, or None for the default. Set via :func:`set_active_profile`.
#: Mirrors the legacy ``_OUTLINE_VARIANT`` global: one process-wide selection
#: so the prompt builders and the parser read a single source of truth.
_ACTIVE_PROFILE: PromptProfile | None = None
def active_profile() -> PromptProfile:
    """The process-wide active profile (the default when none has been set)."""
    return _ACTIVE_PROFILE if _ACTIVE_PROFILE is not None else DEFAULT_PROFILE


def set_active_profile(profile: PromptProfile | None) -> None:
    """Select the active prompt profile process-wide.

    ``None`` restores the default (today's ``v6`` prompts). The profile is read
    at prompt-build time by the resolution engine and at parse time by the
    response parser, so the two sides stay in sync automatically.
    """
    global _ACTIVE_PROFILE
    _ACTIVE_PROFILE = profile


def set_outline_variant(variant: int | None) -> None:
    """Back-compat shim: select the outline axis via the legacy int form.

    Maps the old ``1``–``5`` (or ``None``/``0`` for the baseline) onto the
    active profile's :attr:`outline` field, preserving the other axes. This
    keeps the existing ``set_outline_variant`` call site in ``live_eval.py``
    working while the outline variants are unified into the profile layer.
    """
    # s27-79: delegate to with_variant — the old shim REBUILT the profile
    # naming 5 of 10 axes, silently resetting rule_emphasis,
    # conflict_summary_mode, side_ordering, parse_repair_mode and
    # retry_schedule to defaults against its own "preserving the other
    # axes" docstring.
    mode = _INT_TO_OUTLINE.get(variant) if variant else OutlineMode.NONE
    if variant and mode is None:
        return  # unknown variant → no-op (matches the old guard)
    set_active_profile(active_profile().with_variant(outline=mode))


def get_outline_variant() -> int | None:
    """Back-compat shim: the legacy int outline variant, or None for baseline."""
    mode = active_profile().outline
    if mode is OutlineMode.NONE:
        return None
    for n, m in _INT_TO_OUTLINE.items():
        if m is mode:
            return n
    return None


# ---------------------------------------------------------------------------
# Env-driven profile (live eval A/B)
# ---------------------------------------------------------------------------

#: Every environment variable ``profile_from_env`` reads. A run that sets
#: any of them is an environment-driven prompt arm, and the provider path
#: leaves the active profile alone for it (:func:`env_prompt_arm_active`).
#: The reader and that gate must name the same axes: the gate once carried
#: its own copy of this list, six names against the reader's eleven, so a
#: run that set only one of the other five had the calibrated section
#: installed over its environment profile while its banner named the
#: environment arm.
PROMPT_ENV_AXES: tuple[str, ...] = (
    "CAPYBASE_PROMPT_LAYOUT",
    "CAPYBASE_PROMPT_HISTORY",
    "CAPYBASE_PROMPT_POSITION",
    "CAPYBASE_PROMPT_OUTLINE",
    "CAPYBASE_PROMPT_VARIANT",
    "CAPYBASE_PROMPT_EXAMPLES",
    "CAPYBASE_PROMPT_RULE_EMPHASIS",
    "CAPYBASE_PROMPT_CONFLICT_SUMMARY",
    "CAPYBASE_PROMPT_SIDE_ORDERING",
    "CAPYBASE_PROMPT_PARSE_REPAIR",
    "CAPYBASE_PROMPT_RETRY_SCHEDULE",
)


def env_prompt_arm_active() -> bool:
    """Whether the environment sets a prompt axis. Then the active profile
    is the environment's and no calibrated section may replace it."""
    return any(os.environ.get(v, "").strip() for v in PROMPT_ENV_AXES)


def _env_enum(EnumCls, env_var: str, default) -> "Enum":
    raw = os.environ.get(env_var, "").strip().lower()
    if not raw:
        return default
    try:
        return EnumCls(raw)
    except ValueError:
        return default


def profile_from_env() -> PromptProfile:
    """Read a profile from ``CAPYBASE_PROMPT_*`` env vars (live eval A/B).

    Recognized vars (all optional; each defaults to today's value):

    - ``CAPYBASE_PROMPT_LAYOUT``      → ``json_v6`` / ``markdown_code``
    - ``CAPYBASE_PROMPT_HISTORY``     → ``untrusted`` / ``neutral`` / ``stripped``
    - ``CAPYBASE_PROMPT_POSITION``    → ``bottom`` / ``top_heavy`` / ``sandwiched``
    - ``CAPYBASE_PROMPT_OUTLINE``     → ``none`` / ``v1``..``v5``
    - ``CAPYBASE_PROMPT_EXAMPLES``    → int (few-shot example cap)
    - ``CAPYBASE_PROMPT_VARIANT``     → legacy alias for the outline axis (1-5)
    - ``CAPYBASE_PROMPT_RULE_EMPHASIS`` → ``plain`` / ``formatted``
    - ``CAPYBASE_PROMPT_CONFLICT_SUMMARY`` → ``full`` / ``intent_only`` / ``none``
    - ``CAPYBASE_PROMPT_SIDE_ORDERING`` → ``current_first`` / ``base_first``
    - ``CAPYBASE_PROMPT_PARSE_REPAIR``  → ``auto_repair`` / ``strict``
    - ``CAPYBASE_PROMPT_RETRY_SCHEDULE`` → ``standard`` / ``light`` / ``aggressive``

    Unknown values are ignored (the axis keeps its default) so a typo never
    produces an unparseable profile.
    """
    # PROMPT_ENV_AXES is the one spelling of the variable names; the
    # unpack keeps the reader from growing its own copy of the list
    # (the gate once carried six names against the reader's eleven).
    (layout_var, history_var, position_var, outline_var, variant_var,
     examples_var, rule_emphasis_var, conflict_summary_var,
     side_ordering_var, parse_repair_var, retry_schedule_var,
     ) = PROMPT_ENV_AXES
    layout = _env_enum(OutputLayout, layout_var, OutputLayout.JSON_V6)
    history = _env_enum(HistoryFraming, history_var, HistoryFraming.UNTRUSTED)
    position = _env_enum(InstructionPosition, position_var, InstructionPosition.BOTTOM)
    outline = _env_enum(OutlineMode, outline_var, OutlineMode.NONE)
    # Legacy alias: CAPYBASE_PROMPT_VARIANT=<1-5> selects the outline axis.
    legacy = os.environ.get(variant_var, "").strip()
    if legacy and outline is OutlineMode.NONE:
        try:
            mode = _INT_TO_OUTLINE.get(int(legacy))
            if mode is not None:
                outline = mode
        except ValueError:
            pass
    try:
        example_limit = int(os.environ.get(examples_var, "2"))
        if example_limit < 0:
            # RR19-14: align with from_dict's own non-negative
            # validation — the slicing claim was refuted by the
            # consumer's max(0, ...) guard, but the two profile
            # paths should agree on the value space.
            example_limit = 0
    except (TypeError, ValueError):
        example_limit = 2
    # RR15-50: the five axes profile_from_env never read — live A/B runs
    # set the env vars and silently evaluated under the defaults.
    rule_emphasis = _env_enum(
        RuleEmphasis, rule_emphasis_var, RuleEmphasis.PLAIN)
    conflict_summary = _env_enum(
        ConflictSummaryMode, conflict_summary_var,
        ConflictSummaryMode.FULL)
    side_ordering = _env_enum(
        SideOrdering, side_ordering_var,
        SideOrdering.CURRENT_FIRST)
    parse_repair = _env_enum(
        ParseRepairMode, parse_repair_var,
        ParseRepairMode.AUTO_REPAIR)
    retry_schedule = _env_enum(
        RetrySchedule, retry_schedule_var,
        RetrySchedule.STANDARD)
    return PromptProfile(
        output_layout=layout,
        history_framing=history,
        instruction_position=position,
        outline=outline,
        example_limit=example_limit,
        rule_emphasis=rule_emphasis,
        conflict_summary_mode=conflict_summary,
        side_ordering=side_ordering,
        parse_repair_mode=parse_repair,
        retry_schedule=retry_schedule,
    )
