"""A candidate transformation record, as the live consumers read one.

The replay plan, the adaptation and the upstream check take a record
carrying an obligation id, the two symbols and the evidence for the
rename; they decide what it is worth — the record never says. The walk
that once derived these records from an intent graph is gone with its
last consumer; the tests build their own.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CandidateTransformation:
    obligation_id: str
    old_symbol: str
    new_symbol: str
    evidence: tuple[str, ...] = field(default=())
