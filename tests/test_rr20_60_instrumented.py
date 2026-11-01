"""RR20-60: instrumented's extract receives positional args too."""

from __future__ import annotations

from capybase.instrumentation import instrumented


class _Journal:
    def __init__(self):
        self.events = []

    def emit(self, name, fields):
        self.events.append((name, fields))


class _Host:
    def __init__(self):
        self.journal = _Journal()


def test_rr20_60_extract_receives_positional_args():
    """(fails pre-fix: extract(result, **kwargs) raised TypeError for
    any extract with positional parameters, and the never-break
    blanket except swallowed it — the event simply never appeared):
    the extract callable receives the positional arguments (minus the
    host) beside the kwargs; kwargs-only extracts keep working."""
    host = _Host()

    @instrumented("evt", extract=lambda r, unit_id, mode: {
        "unit": unit_id, "mode": mode, "n": len(r)})
    def run(self, unit_id, *, mode="x"):
        return [1, 2, 3]

    out = run(host, "u-7", mode="fast")
    assert out == [1, 2, 3]
    (name, fields), = host.journal.events
    assert name == "evt"
    assert fields == {"unit": "u-7", "mode": "fast", "n": 3}


def test_rr20_60_kwargs_only_extract_still_works():
    host = _Host()

    @instrumented("evt2", extract=lambda r, **kw: {"len": len(r)})
    def run2(self, whatever):
        return "abcd"

    run2(host, 1)
    (name, fields), = host.journal.events
    assert fields == {"len": 4}


def test_rr20_60_default_fields_and_no_journal_noop():
    host = _Host()

    @instrumented("evt3")
    def run3(self):
        return [1]

    run3(host)
    (name, fields), = host.journal.events
    assert fields["result_type"] == "list"
    # no journal on the host -> silent no-op
    class _Bare:
        pass

    @instrumented("evt4")
    def run4(self):
        return 1

    assert run4(_Bare()) == 1
