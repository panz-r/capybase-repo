"""RR20-56: truncation must not leave markdown fences open."""

from __future__ import annotations

from capybase.resolution_engine import _truncate_lines


def test_rr20_56_truncation_closes_opened_fences():
    """(fails pre-fix: a fenced block cut by the truncation left the
    fence OPEN — everything after it in the prompt rendered as code):
    one closing fence rebalances an odd fence count; even counts and
    short texts unchanged."""
    fenced = "```rust\nfn a() {}\nfn b() {}\nfn c() {}\nfn d() {}\n```\n"
    out = _truncate_lines(fenced, max_lines=5)
    fence_count = sum(1 for ln in out.splitlines()
                      if ln.lstrip().startswith("```"))
    assert fence_count % 2 == 0            # pre-fix: 1 (open)
    assert out.endswith("...")
    # an already-balanced head is untouched
    balanced = "text\n```js\nx\n```\nmore\nmore2\nmore3\n"
    out2 = _truncate_lines(balanced, max_lines=5)
    assert sum(1 for ln in out2.splitlines()
               if ln.lstrip().startswith("```")) == 2
    # short text passthrough
    assert _truncate_lines("a\nb", 5) == "a\nb"
