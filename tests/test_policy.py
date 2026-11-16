

def test_rr26_36_the_text_gate_is_unconditional_and_modes_normalize():
    """RR26-36 (fails pre-fix on both legs): (A) the binary gate ran
    only when supported_file_kinds carried the literal 'text' — the
    knob's apparent meaning is a LANGUAGE list (config default
    ['text']), so a config like {'python'} silently DISABLED the
    gate: a UU .so conflict rode into text merge algorithms
    (probe pre-fix: binary accepted). The gate is UNCONDITIONAL —
    binary corruption is not a legitimate configuration. (B) the mode
    check was case-strict — 'uu' (a hand-built or differently-parsed
    UnmergedPath) read 'unsupported conflict mode' and escalated a
    solvable conflict; the mode normalizes (strip+upper), and the
    skip reason still names the original spelling."""
    from unittest.mock import patch
    from capybase.git_backend import UnmergedPath
    from capybase.policy import Policy

    class DummyGit:
        repo = _ISOLATED_REPO

    # Leg A: binary NEVER rides, whatever the knob lists (pre-fix:
    # accepted under {'python'})
    for kinds in ({"python"}, set(), {"text"}, {"code", "python"}):
        p = Policy(DummyGit(), supported_file_kinds=kinds)
        with patch("capybase.policy.looks_like_text_via_stages",
                   return_value=False):
            dec = p.classify([UnmergedPath("binary.so", "UU", {})])
        assert dec.skipped and dec.skipped[0].reason == "non-text file"
        assert not dec.supported, kinds

    # text files ride as before (control)
    p = Policy(DummyGit(), supported_file_kinds={"python"})
    with patch("capybase.policy.looks_like_text_via_stages",
               return_value=True):
        dec = p.classify([UnmergedPath("main.py", "UU", {})])
    assert dec.supported and not dec.skipped

    # Leg B: cased/padded modes normalize; garbage still refuses with
    # its ORIGINAL spelling in the reason
    with patch("capybase.policy.looks_like_text_via_stages",
               return_value=True):
        ok = p.classify([UnmergedPath("a.py", "uu", {}),
                         UnmergedPath("b.py", " aa ", {})])
        assert len(ok.supported) == 2 and not ok.skipped
        bad = p.classify([UnmergedPath("c.py", "ZZ", {})])
    assert bad.skipped[0].reason == "unsupported conflict mode ZZ"


# NEVER pin repo=_ISOLATED_REPO: git operations then create /tmp/.git, which
# pollutes the host's SHARED tmp ancestry for unrelated tooling (the
# api-gateway credential-boundary incident). An isolated per-module
# temp dir serves the same purpose. Defined at the file tail — test
# functions resolve it at call time.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
