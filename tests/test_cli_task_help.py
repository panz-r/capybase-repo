"""The ``--task`` help states the contract calibrate keeps with profiles.

The help text spliced two retired sentences into one and got both halves
backwards: it claimed the stored profile is "replaced, not consulted"
while the sweep loads the stored profile and hands it to the calibration
run as ``existing_profile`` (its embeddings calibration carries over when
the model matches), and it garbled "the winning profile is writes a NEW
unique model_profile.<id>.json" where the live contract is that the
result goes to a new, unique path and nothing overwrites an existing
profile.
"""

from __future__ import annotations

from capybase.cli import build_parser


def _task_help() -> str:
    """The help string of ``calibrate --task`` (the option lives on the
    calibrate subparser, under the top-level parser's subparsers)."""
    for action in build_parser()._actions:
        choices = getattr(action, "choices", None) or {}
        if "calibrate" in choices:
            for sub in choices["calibrate"]._actions:
                if "--task" in sub.option_strings:
                    return sub.help or ""
    raise AssertionError("--task not found under the calibrate subparser")


def test_task_help_states_the_live_profile_contract():
    help_text = _task_help()
    # The stored profile IS consulted (the sweep is handed it as
    # existing_profile): "replaced, not consulted" is the opposite of
    # what calibrate does.
    assert "replaced, not consulted" not in help_text
    assert "consulted" in help_text
    # The result goes to a NEW, unique path — nothing overwrites an
    # existing profile.
    assert "unique" in help_text
    # The retired text was two sentences spliced mid-clause; each claim
    # must be one coherent sentence.
    assert "is writes" not in help_text
