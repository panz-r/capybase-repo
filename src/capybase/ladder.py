"""THE SEMANTIC LADDER's stop vocabulary.

The cheap-to-expensive ladder runs a candidate through levels of
evidence — the trees' own tests, transplanted tests, cheap probes, the
differential stream, model-proposed inputs — and the run loop stops on
one of four reasons, named here: SUFFICIENTLY_EVIDENCED or
COUNTEREXAMPLE_FOUND (a level that already found a witness never invites
a more expensive one), BUDGET_EXHAUSTED when the trim bit, ALL_LEVELS_RAN
otherwise.

The policy that decided which levels a candidate deserved from its risk
and a budget — the risk table, the level costs and the plan record — had
no caller and is gone; the run loop reads the stop reasons alone.
"""

from __future__ import annotations

#: the run loop's stop vocabulary (SA21's wiring consumes it)
STOP_SUFFICIENTLY_EVIDENCED = "sufficiently_evidenced"
STOP_COUNTEREXAMPLE_FOUND = "counterexample_found"
STOP_BUDGET_EXHAUSTED = "budget_exhausted"
STOP_ALL_LEVELS_RAN = "all_levels_ran"
