"""`capybase tier-a` is gone.

The command asked whether the planner may bypass Git entirely, gated on
a plan-correctness measurement no session produces: it could only answer
"not now", and nothing read the record it wrote. The command and its
module are removed; a run that still names it is refused as any unknown
command is.
"""

from __future__ import annotations

import importlib

import pytest


def test_the_command_is_refused_as_unknown(capsys):
    from capybase.cli import main
    with pytest.raises(SystemExit) as stopped:
        main(["tier-a", "."])
    assert stopped.value.code == 2            # argparse: invalid choice
    assert "tier-a" not in capsys.readouterr().out


def test_the_module_is_gone():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("capybase.tier_a")
