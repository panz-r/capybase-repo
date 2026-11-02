"""RR25-33: the human review-bundle renderer — metadata
shape tolerance, outgrowing fences, and honest formatting.
"""

def test_rr25_33_metadata_shapes_fences_and_blockquote(tmp_path):
    """RR25-33 (probe verbatim: structural_metadata['provenance']
    as the STRING 'plain_llm' crashed .get inside the swallowed
    wrapper — review-bundle.md was NEVER WRITTEN (out.exists()
    False) while the CLI printed its path; hardcoded 3-backtick
    fences broke on Markdown/Rust-doc/Python-docstring conflicts
    carrying embedded triple backticks; only the FIRST line of a
    multi-line candidate explanation rode the blockquote; and the
    float formats crashed on string consensus stats). The
    metadata reads are dict-guarded, the fence OUTGROWS any
    embedded backtick run, every explanation line rides the
    blockquote, and numeric formats degrade to str()."""
    from types import SimpleNamespace

    from capybase.conflict_model import (
        CandidateResolution, ConflictSide, ConflictUnit)
    from capybase.escalation import write_review_bundle

    md_text = "# doc\n\n```\ncode\n```\n"
    unit = ConflictUnit(
        session_id="s", step_index=0, unit_id="u1",
        path="README.md", conflict_type="content",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="b\n" + md_text),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text="c\n" + md_text),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text="r\n" + md_text),
        original_worktree_text="b\n",
        structural_metadata={
            "provenance": "plain_llm",           # a string, not a dict
            "merge_direction": "modify/delete",  # a string too
        })
    cand = CandidateResolution(
        candidate_id="c1", unit_id="u1", model_name="m",
        prompt_version="v1", resolved_text="merged\n",
        explanation="line one of the reasoning\nline two escapes "
                    "the old blockquote")
    alt = CandidateResolution(
        candidate_id="c2", unit_id="u1", model_name="m",
        prompt_version="v1", resolved_text="alt\n")
    paths = SimpleNamespace(final=tmp_path, session_id="s1")
    out = write_review_bundle(
        paths, reason="t", unit=unit, candidate=cand,
        alternates=[alt],
        consensus={"entropy": "high", "agreement_score": None})
    assert out.exists()
    body = out.read_text()
    assert "````" in body        # the fence outgrew the embedded run
    assert "> line one of the reasoning" in body
    assert "> line two escapes the old blockquote" in body
    assert "consensus entropy: high" in body
