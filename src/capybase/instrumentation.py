"""Instrumentation helper pattern (sprint-23 cycle A).

The prompt-assembly instrumentation bug (32 test failures): the event
was emitted inside an if/elif branch where its target variable wasn't
yet assigned. This module provides a pattern that guarantees
instrumentation code runs AFTER a block completes, with the block's
outputs available — eliminating the placement-bug class.

Usage:
    @instrumented("prompt_composition")
    def build_prompt(...):
        ...branching...
        return prompt

    # The decorator emits the event after build_prompt returns,
    # reading the result and any named capture variables.
"""
from __future__ import annotations

import functools
import inspect
from typing import Any, Callable


def instrumented(
    event_name: str,
    *,
    extract: Callable[..., dict[str, Any]] | None = None,
) -> Callable:
    """Decorator that emits a journal event after the function returns.

    The `extract` callable receives the function's return value and
    keyword arguments, returning a dict of fields for the event. If
    not provided, a minimal {result_type, result_len} is emitted.

    The journal is looked up via `self.journal` on the first argument
    (the method's host object). If no journal is present, the
    instrumentation is a no-op — never breaks the primary path.
    """
    def decorator(func: Callable) -> Callable:
        # RR26-34: decide the extract CALL SHAPE ONCE, at decoration —
        # the old try/except-TypeError retry could not tell a
        # SIGNATURE mismatch from an INTERNAL defect in the extract
        # (a None+'str' inside), so an internal TypeError was retried
        # kwargs-only, failed identically, and the never-break blanket
        # swallowed BOTH — zero telemetry, zero signal. With the shape
        # decided by inspection there is no retry to misread.
        _positional_ok = None       # None: unknown (legacy try/except)
        if extract is not None:
            try:
                _sig = inspect.signature(extract)
                _has_varargs = any(
                    p.kind is inspect.Parameter.VAR_POSITIONAL
                    for p in _sig.parameters.values())
                _n_pos = sum(
                    1 for p in _sig.parameters.values()
                    if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                                  inspect.Parameter.POSITIONAL_OR_KEYWORD))
                # result occupies the first slot: extra positionals
                # fit only with *args or a SECOND positional slot
                _positional_ok = _has_varargs or _n_pos > 1
            except (TypeError, ValueError):
                _positional_ok = None   # unintrospectable: legacy path

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            result = func(*args, **kwargs)
            try:
                host = args[0] if args else None
                journal = getattr(host, "journal", None)
                # RR26-34: a journal ATTRIBUTE that is not an emitter
                # (a pathlib.Path to journal.jsonl — a common shape)
                # passed the None check and died at .emit, swallowed
                # whole: every event on path-bearing hosts vanished.
                # Only an EMITTING journal counts.
                if journal is not None and callable(
                        getattr(journal, "emit", None)):
                    # RR20-60: the extract callable receives the
                    # POSITIONAL arguments too (minus the host object)
                    # — the old kwargs-only call raised TypeError for
                    # any extract declared with positional parameters.
                    # The kwargs-only shape (the documented contract)
                    # still emits.
                    if extract is not None:
                        if _positional_ok is None:
                            try:
                                fields = extract(
                                    result, *args[1:], **kwargs)
                            except TypeError:
                                fields = extract(result, **kwargs)
                        elif _positional_ok:
                            fields = extract(
                                result, *args[1:], **kwargs)
                        else:
                            fields = extract(result, **kwargs)
                        if not isinstance(fields, dict):
                            # RR26-34: a non-dict payload would reach
                            # emit as garbage — wrap it, keep the event
                            fields = {"result": str(result),
                                      "extracted": str(fields)}
                    else:
                        fields = {
                            "result_type": type(result).__name__,
                            "result_len": (
                                len(result) if hasattr(result, "__len__")
                                else None),
                        }
                    journal.emit(event_name, fields)
            except Exception:  # noqa: BLE001 — never break the primary path
                pass
            return result
        return wrapper
    return decorator
