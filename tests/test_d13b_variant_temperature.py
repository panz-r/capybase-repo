"""Pin: the prompt-variant sampler takes the caller's temperature override.

A fresh resolve with ``prompt_variants`` on spreads its samples across
semantically-equivalent phrasings, while the sibling parallel sampler draws
the same n at the caller's ``temperature_override`` (the configured base when
none is given). Hard-coding the diverse portfolio's high arm into the variant
sampler made the two seats an A/B over prompt variants compare differ in
temperature as well as phrasing. The pins hold both sides of the contract:
the override rides through, and the diverse portfolio still applies across
the variants on the same base the sibling uses.
"""

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.config import ModelConfig
from capybase.context_builder import ResolveContextBuilder
from capybase.resolution_engine import ResolutionEngine


class TempRecordingClient:
    """Answers every draw with the same parseable candidate; records the
    temperature each request was sent at."""

    def __init__(self):
        self.temps = []

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        from capybase.adapters.llm_openai import LLMResponse

        self.temps.append(temperature)
        return LLMResponse(text='{"resolved_text": "    return 1"}')


def _unit():
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def f():\n    return 1"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    return 2"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    return 3"),
        original_worktree_text="def f():\n<<<<<<< H\n    return 2\n=======\n"
                               "    return 3\n>>>>>>> b\n",
        marker_span=(1, 5),
    )


def _variant_engine(client):
    cfg = ModelConfig(
        samples=3, parallel_samples=True, prompt_variants=True,
    )
    return ResolutionEngine(cfg, client=client)


def test_variant_samples_use_the_callers_override():
    """With an override in hand (escape heat, a probe) every variant draw is
    sent at it — not at the diverse portfolio's high arm."""
    client = TempRecordingClient()
    engine = _variant_engine(client)
    engine.propose(_unit(), ResolveContextBuilder().build(_unit()),
                   temperature_override=0.55)
    assert client.temps, "the variant path drew no samples"
    assert set(client.temps) == {0.55}, client.temps


def test_variant_portfolio_still_applies_with_diverse_sampling():
    """The diverse portfolio survives across the variants, built on the same
    base the sibling uses: the exploratory arm stays at the high
    sampling_temperature (blended up to the override when the override is
    hotter), the conservative arm keeps the configured base."""
    client = TempRecordingClient()
    cfg = ModelConfig(
        samples=3, parallel_samples=True, prompt_variants=True,
        diverse_sampling=True,
    )
    engine = ResolutionEngine(cfg, client=client)
    engine.propose(_unit(), ResolveContextBuilder().build(_unit()),
                   temperature_override=0.55)
    assert client.temps, "the variant path drew no samples"
    # ceil(3/2) exploratory at max(0.7, 0.55), the rest conservative at 0.2.
    assert client.temps.count(0.7) == 2, client.temps
    assert client.temps.count(0.2) == 1, client.temps
