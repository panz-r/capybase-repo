"""Tests for the progress-line spinner.

The spinner manages the bottom terminal line via a daemon thread. These exercise
its state machine (start/pause/resume/stop), frame rotation, the flush_line
coordination primitive, the non-TTY no-op, and message truncation — without
needing a real terminal (isatty/get_width are injected).
"""

from __future__ import annotations

import io
import re
import time

import pytest

from capybase.spinner import Spinner, _FRAMES


def _capture_spinner(*, isatty: bool = True, width: int = 80) -> tuple[Spinner, list]:
    """A Spinner writing to a capture buffer with injected TTY/width.

    ``writes`` collects every raw write to the stream so tests can inspect the
    exact escape sequences and frame sequence.
    """
    writes: list[str] = []

    class _Stream:
        def write(self, s: str) -> int:
            writes.append(s)
            return len(s)

        def flush(self) -> None:
            pass

    s = Spinner(
        _Stream(), isatty=lambda: isatty, get_width=lambda: width
    )
    return s, writes


def _join(writes: list[str]) -> str:
    return "".join(writes)


# ---------------------------------------------------------------------------
# Non-TTY: inert (the test safety guarantee)
# ---------------------------------------------------------------------------


def test_non_tty_start_is_noop():
    """A non-TTY stream never starts the thread; the spinner is inert."""
    s, writes = _capture_spinner(isatty=False)
    s.start("working")
    assert not s.active
    assert writes == []


def test_non_tty_flush_line_uses_plain_print(capsys):
    """flush_line writes the CONFIGURED stream when inactive (non-TTY).

    RR19-79 recalibrated: this pin froze the mechanism (a bare print()
    to stdout) rather than an outcome — with a StringIO stream
    configured, the line landed in STDOUT, past the configured stream:
    exactly the leak RR19-79 names for any non-default spinner in a
    pipeline. The inactive branch now writes self.stream like the
    active one always did (the default-stdout spinner — the only live
    construction — is unchanged)."""
    buf = io.StringIO()
    s = Spinner(buf, isatty=lambda: False)
    s.flush_line("a scrolling line")
    assert "a scrolling line" in buf.getvalue()
    captured = capsys.readouterr()
    assert captured.out == ""


# ---------------------------------------------------------------------------
# Frame rotation
# ---------------------------------------------------------------------------


def test_spinner_paints_multiple_frames_over_time():
    """Over a few intervals the painted frames advance through the rotation."""
    s, writes = _capture_spinner()
    s.start("working")
    # Let it paint ~5 frames at 10fps (interval 0.1s).
    time.sleep(0.55)
    s.stop()
    text = _join(writes)
    # At least two distinct frames were painted (animation is advancing).
    frames_painted = [f for f in _FRAMES if f in text]
    assert len(frames_painted) >= 2


def test_spinner_message_is_on_the_line():
    """The painted line carries the status message alongside the spinner."""
    s, writes = _capture_spinner()
    s.start("resolving conflicts")
    time.sleep(0.15)
    s.stop()
    text = _join(writes)
    assert "resolving conflicts" in text


def test_set_updates_message():
    """set() updates the status; subsequent frames carry the new message."""
    s, writes = _capture_spinner()
    s.start("first")
    time.sleep(0.15)
    s.set("second")
    time.sleep(0.15)
    s.stop()
    text = _join(writes)
    assert "second" in text


# ---------------------------------------------------------------------------
# pause/resume
# ---------------------------------------------------------------------------


def test_pause_clears_bottom_line_and_suppresses():
    """pause() clears the bottom line and stops painting until resume()."""
    s, writes = _capture_spinner()
    s.start("working")
    time.sleep(0.2)  # paint a few frames
    s.pause()
    # Drain any frame in flight at pause time, then snapshot the write count.
    time.sleep(0.35)
    after_pause = len(writes)
    # While paused, no new frames should be written. Wait several intervals.
    time.sleep(0.4)
    during_pause = len(writes) - after_pause
    # Now resume and confirm painting restarts (sanity).
    s.resume()
    time.sleep(0.2)
    after_resume = len(writes)
    s.stop()
    # While paused, no frames were written.
    assert during_pause == 0, (
        f"{during_pause} frames painted while paused — pause() must suppress"
    )
    # After resume, frames resumed (the spinner recovered).
    assert after_resume > after_pause, "resume() should restart painting"
    # A clear (\r + erase) was emitted by pause().
    text = _join(writes)
    assert "\r\x1b[K" in text


def test_resume_restarts_painting():
    s, writes = _capture_spinner()
    s.start("working")
    time.sleep(0.1)
    s.pause()
    time.sleep(0.2)
    before_resume = len(writes)
    s.resume()
    time.sleep(0.2)
    s.stop()
    # Frames were painted after resume (len grew).
    assert len(writes) > before_resume


# ---------------------------------------------------------------------------
# flush_line coordination
# ---------------------------------------------------------------------------


def test_flush_line_clears_then_prints_when_painting():
    """When the spinner is painting, flush_line clears the bottom line first,
    then writes the scrolling line (so they never garble)."""
    s, writes = _capture_spinner()
    s.start("working")
    time.sleep(0.15)  # ensure painting
    s.flush_line("a scrolling line")
    s.stop()
    # The scrolling line is present, preceded by a clear.
    text = _join(writes)
    assert "a scrolling line\n" in text
    assert "\r\x1b[K" in text


def test_flush_line_works_when_paused():
    """flush_line during pause just prints (no clear needed; not painting)."""
    s, writes = _capture_spinner()
    s.start("working")
    time.sleep(0.1)
    s.pause()
    s.flush_line("scrolled while paused")
    s.stop()
    text = _join(writes)
    assert "scrolled while paused\n" in text


# ---------------------------------------------------------------------------
# stop / cleanup
# ---------------------------------------------------------------------------


def test_stop_clears_bottom_line():
    s, writes = _capture_spinner()
    s.start("working")
    time.sleep(0.15)
    s.stop()
    # After stop, a clear was emitted (the bottom line is clean).
    text = _join(writes)
    assert "\r\x1b[K" in text


def test_stop_final_msg_printed():
    """stop(final_msg) leaves a final message after clearing the bottom line."""
    s, writes = _capture_spinner()
    s.start("working")
    time.sleep(0.15)
    s.stop(final_msg="done")
    text = _join(writes)
    assert text.rstrip().endswith("done")


def test_stop_is_idempotent():
    s, writes = _capture_spinner()
    s.start("working")
    time.sleep(0.1)
    s.stop()
    s.stop()  # second stop is a safe no-op
    assert not s.active


# ---------------------------------------------------------------------------
# Truncation
# ---------------------------------------------------------------------------


def test_long_message_truncated_to_width():
    """A message longer than the terminal width is truncated with … so the line
    never wraps (wrapping would break the in-place repaint)."""
    s, writes = _capture_spinner(width=30)
    s.start("x" * 200)
    time.sleep(0.15)
    s.stop()
    text = _join(writes)
    # Find a painted frame line (starts with \r). Strip BOTH SGR and erase CSI.
    line = next((p for p in text.split("\r") if p.strip()), "")
    visible = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line)  # strip all CSI (SGR + erase)
    assert "…" in visible
    assert len(visible.rstrip()) <= 30


def test_spinner_thread_survives_paint_exception():
    """A transient paint failure (e.g. get_terminal_size error) must NOT kill the
    thread — if it did, the spinner would vanish permanently and never resume
    after a pause (the reported bug: no progress line after a manual edit)."""
    call_count = {"n": 0}

    def boom_then_width():
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise OSError("transient terminal error")
        return 80  # subsequent calls succeed

    writes: list[str] = []

    class _Stream:
        def write(self, s: str) -> int:
            writes.append(s)
            return len(s)

        def flush(self) -> None:
            pass

    s = Spinner(_Stream(), isatty=lambda: True, get_width=boom_then_width)
    s.start("working")
    # Let several frames attempt (first throws, rest should paint).
    time.sleep(0.45)
    s.stop()
    text = _join(writes)
    # Despite the first-frame exception, frames DID paint after it (the thread
    # survived and recovered — animation isn't permanently dead).
    frames_painted = sum(1 for f in _FRAMES if f in text)
    assert frames_painted >= 1, "spinner thread died on a paint exception"


def test_rr19_79_inactive_flush_line_writes_the_configured_stream():
    """RR19-79 (adopted as STREAM-FAITHFULNESS with the impact
    calibrated): the inactive branch's bare print() wrote to sys.stdout
    regardless of the configured stream — identical for the default
    stdout spinner (the only live construction: orchestrator's
    Spinner()), but corrupting redirected data for any stderr- or
    file-directed spinner in a non-TTY pipeline. The write now targets
    self.stream, active or not."""
    import io
    from capybase.spinner import Spinner
    buf = io.StringIO()
    sp = Spinner(stream=buf, isatty=lambda: False)  # inactive (non-TTY)
    sp.flush_line("Evaluating Candidate 1...")
    assert "Evaluating Candidate 1..." in buf.getvalue()
    # and nothing leaked to stdout (the old print's destination)
    import contextlib
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        sp.flush_line("second line")
    assert out.getvalue() == ""
    assert "second line" in buf.getvalue()


def test_rr21_05_final_msg_reaches_the_stream_in_every_state():
    """RR21-05 (fails pre-fix, both legs): stop() returned
    IMMEDIATELY when inactive — the non-TTY shape (CI, redirection,
    pipes: start() is a designed no-op, no thread ever ran) — so the
    completion summary never reached the stream at all; and when
    active but _painting False (stop before the first frame paints,
    or right after a pause), the `if final_msg` nested inside
    `if self._painting` skipped the write the same way. flush_line
    already falls back to a plain stream-faithful write in the
    inactive state (RR19-79); stop's final message rides it too."""
    import io
    from capybase.spinner import Spinner
    # leg 1: non-TTY (a StringIO is not a TTY) — start() is a no-op
    buf = io.StringIO()
    s = Spinner(stream=buf)
    s.start("working")
    s.stop(final_msg="done: reconciled 3 picks")
    assert "done: reconciled 3 picks" in buf.getvalue()
    # stop with no message stays a silent no-op
    buf2 = io.StringIO()
    s2 = Spinner(stream=buf2)
    s2.start("working")
    s2.stop()
    assert buf2.getvalue() == ""
    # leg 2: TTY path, stopped before any frame paints (_painting
    # False) — the message must still land
    buf3 = io.StringIO()
    s3 = Spinner(stream=buf3, isatty=lambda: True,
                 get_width=lambda: 80)
    s3.start("working")
    s3.stop(final_msg="done before first frame")
    assert "done before first frame" in buf3.getvalue()


def test_rr24_68_truncation_fits_the_visible_width():
    """RR24-68 (fails pre-fix): the truncation sliced msg by RAW
    length — ANSI bytes counted toward the cut, so an
    escape-bearing message barely truncated (probe pre-fix:
    visible 24 against width 20 — the wrapped line broke the
    in-place repaint at 10 FPS) and raw slicing could sever an
    escape mid-sequence (color bleed). The cut is by VISIBLE
    characters now; a truncated line drops the message's colors
    (terminal integrity wins)."""
    from capybase.spinner import Spinner

    def render(msg, width):
        sp = Spinner(get_width=lambda: width, isatty=lambda: False)
        sp._msg = msg
        return sp._format("⠋")

    # the victim: escape-bearing message, still over width pre-fix
    out = render("\x1b[32m" + "a" * 30 + "\x1b[0m tail", 20)
    sp = Spinner(get_width=lambda: 20, isatty=lambda: False)
    assert sp._visible_len(out) <= 20
    assert out.endswith("…")
    # no severed escape sequences survive
    import re
    assert all(re.fullmatch(r"\x1b\[[0-9;]*m", e)
               for e in re.findall(r"\x1b\[[0-9;]*m", out))
    # plain long messages still fit, with the ellipsis
    out2 = render("word " * 20, 12)
    assert sp._visible_len(out2) <= 12
    # short messages untouched
    out3 = render("tiny", 40)
    assert "tiny" in out3
