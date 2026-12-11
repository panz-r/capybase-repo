"""M13-8 (S30-59): THE ROUTING PHASES — pre-candidate and
post-candidate, named so an offline learner cannot mis-pair.

THE PHASE LAW: PRE-CANDIDATE features reference ORIGINAL-SERIES
relationships only — no candidate exists yet at a pre-candidate
decision point. POST-CANDIDATE features are candidate-relative and may
only affect LATER decisions.

The feature extractors this module once carried — the original-series
pair, the candidate-relative pair, and the mis-pair guard — had no
caller and are gone. The orchestrator tags the post-candidate residual
count it journals with POST_CANDIDATE; the pre-candidate features never
arrived.
"""

from __future__ import annotations

#: the phase vocabulary (closed): only POST_CANDIDATE is ever a phase —
#: the pre-candidate features never arrived
POST_CANDIDATE = "post_candidate"
