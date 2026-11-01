

def test_rr22_26_zero_byte_creation_and_deletion_nullify_paths():
    """RR22-26 (fails pre-fix — the ChangeGroup invariant broke): a
    ZERO-BYTE file creation emits 'new file mode' with NO ---/+++
    lines, so the diff-header-derived old_path stayed populated and
    created=True rode a group claiming an old file existed —
    downstream (transport, materialization) read preimages for a
    file that never was. The symmetric deletion leg kept new_path.
    The mode lines now nullify the absent side, matching what
    ---/+++ /dev/null does for content-bearing files."""
    from capybase.patch_map.parser import parse_patch
    # zero-byte creation (verbatim git diff output)
    create = ("diff --git a/empty.txt b/empty.txt\n"
              "new file mode 100644\n"
              "index 0000000..e69de29\n")
    g = parse_patch(create)[0]
    assert (g.old_path, g.new_path, g.created, g.deleted) == \
        (None, "empty.txt", True, False)
    # zero-byte deletion
    delete = ("diff --git a/empty.txt b/empty.txt\n"
              "deleted file mode 100644\n"
              "index e69de29..0000000\n")
    g2 = parse_patch(delete)[0]
    assert (g2.old_path, g2.new_path, g2.created, g2.deleted) == \
        ("empty.txt", None, False, True)
    # controls (green both sides): the content-bearing forms ride
    # ---/+++ /dev/null as before; a modification keeps both paths
    content = ("diff --git a/x.py b/x.py\n"
               "new file mode 100644\n"
               "index 0000000..1111111\n"
               "--- /dev/null\n+++ b/x.py\n"
               "@@ -0,0 +1 @@\n+hi\n")
    g3 = parse_patch(content)[0]
    assert (g3.old_path, g3.new_path, g3.created) == \
        (None, "x.py", True)
    mod = ("diff --git a/x.py b/x.py\n"
           "index 1111111..2222222 100644\n"
           "--- a/x.py\n+++ b/x.py\n"
           "@@ -1 +1 @@\n-hi\n+bye\n")
    g4 = parse_patch(mod)[0]
    assert (g4.old_path, g4.new_path, g4.created, g4.deleted) == \
        ("x.py", "x.py", False, False)
