

def test_rr20_15_nested_opener_in_base_section_raises():
    """RR20-15 (fails pre-fix: NO raise — the truncated block's base
    silently absorbed the NEXT block's opener as base text, and the
    next block's content rode into this block's replayed side through
    the divider; the following well-formed block was destroyed). The
    current and replayed sides already carried the guard; the base
    section now does too."""
    import pytest
    from capybase.adapters.parsers import parse_marker_blocks

    text = (
        "<<<<<<< current_1\n"
        "||||||| base_1\n"
        "<<<<<<< current_2\n"
        "=======\n"
        "replayed_1\n"
        ">>>>>>> replayed_1\n"
    )
    with pytest.raises(ValueError, match="nested '<<<<<<<'"):
        parse_marker_blocks(text)
    # a well-formed diff3 block with marker-free base parses (control)
    ok = (
        "<<<<<<< HEAD\n"
        "one\n"
        "||||||| merged-common-ancestors\n"
        "base line\n"
        "=======\n"
        "two\n"
        ">>>>>>> side\n"
    )
    (b,) = parse_marker_blocks(ok)
    assert b.base_text == "base line"


def test_rr20_16_json_tagged_code_fence_resolves():
    """RR20-16 (fails pre-fix: None — every ```json fence was skipped
    as 'the metadata block'): when the TARGET FILE is JSON
    (package.json, tsconfig...), the model tags the code fence ```json
    too. A json fence is metadata only when a non-json code fence
    accompanies it; with json-only fences the FIRST is the resolved
    document, the second the metadata."""
    from capybase.adapters.parsers import _extract_markdown_code_block as ex

    victim = (
        "Here is the resolved package.json:\n"
        "```json\n"
        "{\n  \"name\": \"project\",\n  \"version\": \"2.0.0\"\n}\n"
        "```\n"
        "```json\n"
        "{\n  \"explanation\": \"Bumped version\"\n}\n"
        "```\n"
    )
    body = ex(victim)
    assert body is not None
    assert "\"version\": \"2.0.0\"" in body      # the FIRST json block

    # controls: the designed shapes unchanged —
    # (a) python code + json metadata: metadata still skipped
    code_meta = ("```python\nx = 1\n```\n```json\n{\"e\": 1}\n```\n")
    assert ex(code_meta) == "x = 1"
    # (b) bare fence counts as code
    assert ex("```\nplain\n```\n") == "plain"
    # (c) a single json fence alone IS the code (no metadata present)
    assert "\"k\"" in ex("```json\n{\"k\": 1}\n```\n")
