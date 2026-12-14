"""Pins for the round-67 evidence-fold / submodule-populate batch.

Synthetic shapes only: repo-derived text arrives in this codebase
decoded with surrogateescape, so a lone surrogate can ride in a
promoted rule's pattern or an evidence record's subject path — and an
artifact writer must never raise at its strict utf-8 handle. The
JSON escape (the experience store's choice) keeps the file pure ASCII
and any reader reads it."""

from __future__ import annotations

import json

from capybase.evidence_fabric import (
    CLASS_DIRECT_OBSERVATION,
    POLARITY_SUPPORT,
    EntityRef,
    EvidenceRecord,
    Fabric,
)
from capybase.mining import RegistryEntry, RuleRegistry

SURROGATE = "\udcff"  # a lone low surrogate, as surrogateescape emits


def test_registry_append_ascii_escapes_a_surrogated_pattern(tmp_path):
    reg = RuleRegistry(tmp_path / "rules.jsonl")
    entry = RegistryEntry(
        pattern_old=f"call_{SURROGATE}helper(x)",
        pattern_new=f"call_{SURROGATE}helper_impl(x)",
        mechanism="rename", support=2, consistency=1.0)
    reg.append(entry)
    raw = (tmp_path / "rules.jsonl").read_bytes()
    raw.decode("ascii")  # the file is pure ASCII, any reader reads it
    line = json.loads(raw.decode("ascii"))
    assert line["pattern_old"] == f"call_{SURROGATE}helper(x)"
    loaded = reg.load()
    assert loaded and loaded[0].pattern_old == f"call_{SURROGATE}helper(x)"


def test_fabric_save_ascii_escapes_a_surrogated_subject(tmp_path):
    fab = Fabric()
    fab.observe(EvidenceRecord(
        id="rec-1", producer="probe",
        subjects=(EntityRef("file", f"src/{SURROGATE}mod.py"),),
        assertion="the module moved", polarity=POLARITY_SUPPORT,
        evidence_class=CLASS_DIRECT_OBSERVATION))
    path = tmp_path / "fabric.json"
    fab.save(path)
    raw = path.read_bytes()
    raw.decode("ascii")  # the file is pure ASCII, any reader reads it
    d = json.loads(raw.decode("ascii"))
    assert d["records"][0]["subjects"] == [f"file:src/{SURROGATE}mod.py"]
