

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
