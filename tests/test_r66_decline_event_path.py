"""The semantic_investigation decline must carry its path ON the event.

Every other emission of the event passes ``path=`` as a journal field,
so the field populates the event's own slot (journal.emit's contract:
extra fields fill top-level JournalEvent slots — step_index, path,
unit_id). A reader selecting an investigation's events by the event's
``path`` — the way the other emissions are selected — must see the
decline too; a run that declined the investigation for a file must not
read as a run that never asked about it. Synthetic shapes throughout.
"""

from capybase.investigation import CentralInvestigator


class _Unit:
    """A synthetic unit: the only attribute the decline reads is path."""

    def __init__(self, path):
        self.path = path


class _Journal:
    """Records the emitted event's payload AND its own fields."""

    def __init__(self):
        self.emitted = []

    def emit(self, event, payload, **fields):
        self.emitted.append((event, payload, fields))


def test_decline_puts_path_on_the_event_not_only_in_the_payload():
    inv = CentralInvestigator("/somewhere/worktree", journal=_Journal())
    inv._decline(_Unit("src/old/factory.cpp"), "u1", "no_seed", 3)
    event, payload, fields = inv.journal.emitted[0]
    assert event == "semantic_investigation"
    # the event's own path slot carries the unit's file, like the
    # unit/file/revised seats do
    assert fields.get("path") == "src/old/factory.cpp"
    # and the payload no longer keeps a private copy of it
    assert "path" not in payload
    assert payload == {"declined": "no_seed"}
