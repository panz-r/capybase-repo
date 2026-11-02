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


def test_rr26_34_emitting_journals_only_and_no_retry_misread():
    """RR26-34 (fails pre-fix on both legs): (A) the journal gate was
    `is not None` — a host whose `journal` attribute is a PATHlib Path
    (journal.jsonl) passed it and died at .emit, the never-break
    blanket swallowed the AttributeError, and every event on
    path-bearing hosts vanished with zero signal. Only an EMITTING
    journal counts now. (B) the extract call was try/TypeError-retry —
    an INTERNAL defect in the extract (None + 'str') was retried
    kwargs-only, failed identically, and the blanket swallowed both:
    zero telemetry. The call shape is decided ONCE by signature
    inspection (extra positionals fit only with *args or a second
    positional slot — result occupies the first), so there is no
    retry to misread; an internal defect still never breaks the host
    (the doctrine), and a non-dict payload wraps instead of reaching
    emit as garbage."""
    from pathlib import Path
    from capybase.instrumentation import instrumented

    emitted = []

    class Journal:
        def emit(self, name, fields):
            emitted.append((name, dict(fields)))

    # Leg B: a PATH journal is not an emitter — the host runs, no
    # event, no crash (pre-fix: AttributeError swallowed, same silence
    # but by accident of the blanket; the gate now makes it explicit)
    class PathHost:
        journal = Path("/tmp/journal.jsonl")

        @instrumented("run_step")
        def run(self):
            return 100

    assert PathHost().run() == 100
    assert emitted == []

    # the good shapes all emit: two-slot positional extract
    class Pos:
        journal = Journal()

        @instrumented("evt", extract=lambda result, x: {"x": x})
        def go(self, x):
            return 1

    Pos().go(5)
    assert emitted[-1] == ("evt", {"x": 5})

    # result-plus-**kwargs extract under a POSITIONAL call (the shape
    # a naive 'any positional param' routing broke — the slot math
    # must count result's slot)
    class KwOnly:
        journal = Journal()

        @instrumented("evt", extract=lambda result, **kw: {"k": sorted(kw)})
        def go(self, x):
            return 2

    KwOnly().go(7)
    assert emitted[-1] == ("evt", {"k": []})
    KwOnly().go(x=8)
    assert emitted[-1] == ("evt", {"k": ["x"]})

    # *args extract rides the positionals
    class Var:
        journal = Journal()

        @instrumented(
            "evt", extract=lambda result, *a, **kw: {"a": list(a)})
        def go(self, x, y):
            return 3

    Var().go(1, 2)
    assert emitted[-1] == ("evt", {"a": [1, 2]})

    # Leg A: an INTERNAL TypeError in the extract still never breaks
    # the host (the doctrine) — and with the shape pre-decided there
    # is no retry; a non-dict payload wraps instead of emit-garbage
    class Broken:
        journal = Journal()

        @instrumented("evt", extract=lambda result, x: None + "str")
        def go(self, x):
            return 4

    assert Broken().go(9) == 4
    class NonDict:
        journal = Journal()

        @instrumented("evt", extract=lambda result, x: "weird")
        def go(self, x):
            return 5

    NonDict().go(1)
    assert emitted[-1] == ("evt", {"result": "5", "extracted": "weird"})
