"""Encoding helpers for non-UTF-8 file bytes riding as lone surrogates.

Files decoded with ``utf-8`` + ``surrogateescape`` carry non-UTF-8 bytes
as lone surrogates (U+DC80..U+DCFF). Two operations need distinct error
handlers:

- :func:`carrier_bytes` (``surrogateescape``): round-trips original raw
  bytes when writing text back to disk or matching on-disk byte digests.
- :func:`carrier_key` (``surrogatepass``): total and injective on any
  Python ``str`` (including arbitrary surrogates) when hashing or
  comparing keys in memory.

For UTF-8-clean text both return the exact same bytes as
``text.encode("utf-8")``.
"""
from __future__ import annotations


def carrier_bytes(text: str) -> bytes:
    """Encode ``text`` back to raw bytes, round-tripping surrogateescape."""
    return text.encode("utf-8", "surrogateescape")


def carrier_key(text: str) -> bytes:
    """Encode ``text`` injectively for hashing/comparison, tolerating any surrogate."""
    return text.encode("utf-8", "surrogatepass")
