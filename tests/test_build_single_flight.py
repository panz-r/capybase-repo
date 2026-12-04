"""S28-168 — single-flight builds + the SYNTAX_ONLY degrade honored at
the test gate.

The harvest census showed the slow duckdb PASS walls (930-1086s) were
87-98% build seconds, dominated by a CONCURRENT double build at
acceptance (two capped cmake processes starting within ~100ms —
duckdb-0080) plus a third capped gate build AFTER the session had
degraded to SYNTAX_ONLY. Covered here:

The BuildStateTracker single-flight registry: one owner, waiters
adopt its outcome, one-shot release, same-thread reentry never
self-waits, wait-timeout and foreign publish fail open.
RR43-16 (RF-893): item 2's SYNTAX_ONLY-degrade coverage was deleted
with the seat — the orphaned fixtures and this claim went with it; the
registry tests below are the live law.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from capybase.verification import BuildStateTracker


# ---------------------------------------------------------------------------
# The single-flight registry
# ---------------------------------------------------------------------------

def test_first_acquire_owns_and_publish_releases():
    t = BuildStateTracker()
    key = t.build_key("cmake --build build", "int main(){}\n")
    assert key is not None
    assert t.build_acquire(key, 0.1) == (True, None)
    t.build_publish(key, True, "all ok")
    # one-shot: the next acquire runs its own build
    assert t.build_acquire(key, 0.1) == (True, None)


def test_waiter_adopts_owner_outcome():
    t = BuildStateTracker()
    key = t.build_key("cmake --build build", "same content")
    assert t.build_acquire(key, 0.1) == (True, None)
    got: list = []

    def waiter():
        got.append(t.build_acquire(key, 5.0))

    w = threading.Thread(target=waiter)
    w.start()
    time.sleep(0.05)  # let the waiter block on the event
    t.build_publish(key, False, "make: *** Error 1")
    w.join(5)
    assert got == [(False, (False, "make: *** Error 1", False))]


def test_waiter_adopts_timed_out_outcome():
    t = BuildStateTracker()
    key = t.build_key("cmake --build build", "cold tree")
    t.build_acquire(key, 0.1)
    got: list = []

    def waiter():
        got.append(t.build_acquire(key, 5.0))

    w = threading.Thread(target=waiter)
    w.start()
    time.sleep(0.05)
    t.build_publish(key, False, "[ 87%] Building CXX object", timed_out=True)
    w.join(5)
    assert got == [(False, (False, "[ 87%] Building CXX object", True))]


def test_same_thread_reentry_never_self_waits():
    t = BuildStateTracker()
    key = t.build_key("make -j4", "x.c")
    assert t.build_acquire(key, 5.0) == (True, None)
    # a same-thread re-acquire (recursive validation of the same file)
    # must return ownership immediately, never block on itself
    assert t.build_acquire(key, 5.0) == (True, None)


def test_wait_timeout_fails_open_to_ownership():
    t = BuildStateTracker()
    key = t.build_key("make -j4", "x.c")
    t.build_acquire(key, 0.1)  # owner never publishes
    t0 = time.monotonic()
    assert t.build_acquire(key, 0.05) == (True, None)  # fail-open
    assert time.monotonic() - t0 < 1.0


def test_foreign_publish_is_ignored():
    t = BuildStateTracker()
    key = t.build_key("make -j4", "x.c")
    t.build_acquire(key, 0.1)  # owned by this thread
    # a foreign thread cannot publish into someone else's key
    foreign: list = []

    def interloper():
        t.build_publish(key, True, "bogus")
        foreign.append(True)

    th = threading.Thread(target=interloper)
    th.start()
    th.join(5)
    assert foreign == [True]
    # the key is still owned here: this thread's publish wins
    t.build_publish(key, False, "real")
    assert t.build_acquire(key, 0.1) == (True, None)  # released, one-shot


def test_disabled_single_flight_never_shares():
    t = BuildStateTracker(single_flight=False)
    assert t.build_key("make -j4", "x.c") is None
    assert t.build_acquire(None, 5.0) == (True, None)
    t.build_publish(None, True, "out")  # no-op, never raises


def test_build_key_distinguishes_content_and_command():
    t = BuildStateTracker()
    a = t.build_key("cmake --build build", "int x;\n")
    b = t.build_key("cmake --build build", "int y;\n")
    c = t.build_key("make -j4", "int x;\n")
    assert a != b and a != c


def test_build_key_keeps_raw_bytes_apart():
    """A file decoded with surrogateescape carries each raw non-UTF-8
    byte as a lone surrogate. The key's ``replace`` encode mapped every
    one of them to U+FFFD, so two candidates differing in one raw byte
    shared a key and the second adopted the first's build outcome: a
    verdict for bytes it never contained. Here the two bytes are 0xE9
    and 0xE8."""
    t = BuildStateTracker()
    a = t.build_key("make", "int caf\udce9;\n")
    b = t.build_key("make", "int caf\udce8;\n")
    assert a is not None and a != b
    assert t.flap_key("make", "int caf\udce9;\n") != t.flap_key(
        "make", "int caf\udce8;\n")


def test_build_key_is_unchanged_for_clean_text():
    """The carrier encoding is the plain UTF-8 bytes for clean text:
    the key an ordinary build shared under the old encode is the key it
    shares now."""
    import hashlib
    t = BuildStateTracker()
    cmd, content = "cmake --build build", "int main(){}\n"
    assert t.build_key(cmd, content) == hashlib.sha1(
        f"{cmd}\x00{content}".encode("utf-8")).hexdigest()[:16]
