

def test_rr19_80_file_handler_is_utf8_regardless_of_locale(tmp_path):
    """RR19-80: the rotating file handler rode the locale's encoding —
    in an ASCII-locale minimal container, a non-ASCII commit message
    ("Fix résumé parsing") made emit() raise UnicodeEncodeError (the
    record dropped; the module's 'logging must never break a rebase'
    survived only by losing the line). The handler is explicit utf-8
    now, and a non-ASCII record round-trips through the file."""
    import logging
    import locale as _locale
    from capybase.logging_setup import LOGGER_NAME, configure_logging
    log = configure_logging(data_dir=tmp_path, quiet=True)
    handlers = [h for h in log.handlers
                if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert handlers, log.handlers
    # the handler declares utf-8 EXPLICITLY. CALIBRATION: on CPython
    # 3.14+ (this runtime) the stdlib already resolves a None encoding
    # to utf-8 (PEP 686's direction) — the report's ASCII-locale crash
    # is an OLDER-interpreter shape, and the explicit parameter pins
    # the module's best-effort doctrine portably instead of relying on
    # the interpreter's default (green both sides here by design).
    assert handlers[0].encoding is not None
    assert handlers[0].encoding.lower().replace("-", "") == "utf8"
    log.info("Processing commit abc: Fix résumé parsing — §3")
    handlers[0].flush()
    text = (tmp_path / "logs" / "capybase.log").read_text(encoding="utf-8")
    assert "Fix résumé parsing — §3" in text


def test_rr21_21_reconfigure_closes_prior_handlers(tmp_path):
    """RR21-21 (fails pre-fix): removeHandler detaches but does NOT
    close — configure_logging's idempotent reconfiguration left the
    prior RotatingFileHandler's descriptor on capybase.log open
    (probed pre-fix: closed=False after a second call; a second
    handler then breaks rollover's rename on Windows and long-run
    daemons leak one fd per reconfigure). The old handler now
    closes, best-effort, on removal."""
    from capybase.logging_setup import configure_logging
    log1 = configure_logging(data_dir=tmp_path)
    streams = [h.stream for h in log1.handlers
               if hasattr(h, "stream")]
    assert streams
    log1.info("before reconfigure")
    log2 = configure_logging(data_dir=tmp_path)
    assert all(s.closed for s in streams)
    # the new configuration still writes
    log2.info("after reconfigure")
    # and a THIRD reconfigure is equally clean (the second call's
    # handlers close in turn)
    streams2 = [h.stream for h in log2.handlers if hasattr(h, "stream")]
    configure_logging(data_dir=tmp_path)
    assert all(s.closed for s in streams2)


def test_rr23_05_no_handlerless_logger_ever_leaks(tmp_path):
    """RR23-05 (fails pre-fix — raw 'HEAD is detached' hit stderr):
    a read-only home skips the file handler (OSError best-effort) and
    a non-verbose run adds no console handler — an EMPTY handler list
    with propagate=False hands every WARNING+ record to
    logging.lastResort, which dumps unformatted text onto stderr and
    corrupts --quiet/porcelain pipelines. The stdlib protocol:
    NullHandler when no real handler attached."""
    import contextlib
    import io
    import logging as _logging

    from capybase.logging_setup import configure_logging
    blocker = tmp_path / "logs"
    blocker.write_text("not a dir")     # mkdir fails -> no file handler
    log = configure_logging(verbose=False, quiet=False, data_dir=tmp_path)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        log.warning("HEAD is detached; capybase rebases a branch")
    assert err.getvalue() == ""
    assert any(isinstance(h, _logging.NullHandler)
               for h in log.handlers)
    # control (green both sides): a healthy data dir still gets the
    # real file handler
    d2 = tmp_path / "ok"
    log2 = configure_logging(verbose=False, data_dir=d2)
    assert any(type(h).__name__ == "RotatingFileHandler"
               for h in log2.handlers)
    assert not any(isinstance(h, _logging.NullHandler)
                   for h in log2.handlers)


def test_a_non_quiet_configure_restores_the_logging_error_protocol(tmp_path):
    """A quiet configure mutes the stdlib's emit-failure traceback for
    the whole process; the next non-quiet configure must give it back,
    or one quiet call silences handler failures for the process's life."""
    import logging

    from capybase.logging_setup import configure_logging

    real = logging.raiseExceptions
    try:
        configure_logging(quiet=True, data_dir=tmp_path)
        assert logging.raiseExceptions is False
        configure_logging(verbose=True, data_dir=tmp_path)
        assert logging.raiseExceptions is True
        configure_logging(data_dir=tmp_path)
        assert logging.raiseExceptions is True
    finally:
        logging.raiseExceptions = real
