

def test_rr24_39_tab_indented_raises_descriptions_stay_out():
    """RR24-39 (fails pre-fix): the Raises consumer measured indent
    with lstrip(" ") — a tab run survived it, every tab-indented
    line read indent 0, and description sentences ('If value is
    negative.') passed the entry gate into info.raises as exception
    types (comment verification then flagged the docstring for
    spurious exceptions). Tabs expand before measuring."""
    from capybase.adapters.docstring_parser import parse_docstring_params

    doc = ("Summary.\nRaises\n------\n\tValueError\n\t\tIf value is "
           "negative.\n\tKeyError\n\t\tIf key is missing.\n")
    info = parse_docstring_params(doc, lang="python")
    assert info.raises == {"ValueError", "KeyError"}

    # space-indented control (behavior unchanged)
    doc2 = ("Summary.\nRaises\n------\n  ValueError\n    If value is "
            "negative.\n  KeyError\n    If key is missing.\n")
    assert parse_docstring_params(doc2, lang="python").raises == \
        {"ValueError", "KeyError"}

    # RR21-44's indented-method shape still works
    doc3 = "    Summary.\n    Raises\n    ------\n    ValueError\n        If negative.\n    "
    assert parse_docstring_params(doc3, lang="python").raises == \
        {"ValueError"}
