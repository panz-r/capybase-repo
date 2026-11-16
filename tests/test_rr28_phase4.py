"""REVIEW-REPORT-16 / Round 28 Phase 4 — decision-input integrity:
the layers that DECIDE (strategy revision, obsolescence bar, LSP
degradation, method ranking, vanish-guard) judge what they claim to
judge."""


def test_rr28_03_prefix_symbol_cannot_drop_the_frozen_neighbor():
    """RR28-03 (fails pre-fix): the op-drop test was raw substring
    containment against the rationale PROSE — a refuted "bar"
    substring-matched "baritone evolved to ...", silently dropping a
    FROZEN (unimplicated, supported) operation and then narrating it
    as "refuted by build evidence" in the next round's brief. The tie
    is the deciding layer's own boundary matcher now; the inversion
    (a refuted QUALIFIED name must not drop the bare-token sibling)
    is pinned too."""
    from capybase.hypothesis import (EvolutionHypothesis, ClaimVerdict,
                                     HypothesisGraph, claim_from_strings)
    from capybase.decisions import VERDICT_SUPPORTED
    from capybase.repair_strategy import synthesize, revise_strategy
    from capybase.revision import revise, Counterexample

    def _cv(subj, obj, path):
        return ClaimVerdict(
            claim=claim_from_strings(
                "src/old.cpp", subj, "MOVED_TO", path, obj),
            verdict=VERDICT_SUPPORTED)

    # RR38-02 MOVED LAW: the op-drop channel is claim IDENTITY
    # membership (RF-750 stamps claim_ids at synthesis; a hand-built
    # RevisionResult without change records refutes nothing) — the
    # revision is built the production way, implicating the Foo::bar
    # claim's identity, and the boundary half of the original law
    # (refuted "bar" must not catch frozen "baritone") is structural
    # now: identity equality cannot prefix-match.
    # the victim: refuted Foo::bar vs frozen X::baritone
    h = EvolutionHypothesis([_cv("Foo::bar", "bar", "src/n1.cpp"),
                             _cv("X::baritone", "baritone", "src/n2.cpp")])
    strat = synthesize(h)
    g = HypothesisGraph([h])
    rev = revise(
        g,
        Counterexample(
            strategy_kind="whatever",
            failure_signals=["error: 'bar' unresolved"],
            implicated_identities=[h.claims[0].identity]))
    revised = revise_strategy(strat, rev, graph=g)
    rats = [o.rationale for o in revised.operations]
    assert rats == ["X::baritone evolved to baritone — adapt its uses"], rats
    # the genuinely refuted op IS dropped (control)
    assert not any("Foo::bar evolved to bar" == r for r in rats)

    # the inversion: refuting "Wrap::bar" keeps "Baz::bar" (the bare
    # token inside a DIFFERENT qualified name is not the symbol)
    h2 = EvolutionHypothesis([_cv("Baz::bar", "Baz::bar", "src/a.cpp"),
                              _cv("Wrap::bar", "Wrap::bar", "src/b.cpp")])
    strat2 = synthesize(h2)
    g2 = HypothesisGraph([h2])
    rev2 = revise(
        g2,
        Counterexample(
            strategy_kind="whatever",
            failure_signals=["error: 'Wrap::bar' unresolved"],
            implicated_identities=[h2.claims[1].identity]))
    revised2 = revise_strategy(strat2, rev2, graph=g2)
    rats2 = [o.rationale for o in revised2.operations]
    assert rats2 == ["Baz::bar evolved to Baz::bar — adapt its uses"], rats2


def test_rr28_15_negation_framed_evidence_cannot_pass_the_bar():
    """RR28-15 (fails pre-fix): the strong-evidence bar was two
    independent substring tests — one line carrying both markers while
    asserting their negation passed, and the builder's belt re-checks
    with the SAME function so it added nothing. The bar now demands
    the structured shape the stack produces: a parseable
    'proven evolution: old -> new' with non-empty symbols plus the
    subsumption marker."""
    from capybase.replay_plan import meets_obsolete_bar

    neg = ("declined: no proven evolution and nothing "
           "subsumes the effect",)
    assert meets_obsolete_bar(neg) is False  # pre-fix: True
    good = ("proven evolution: Old::foo -> New::foo; the move "
            "subsumes the effect of the edit",)
    assert meets_obsolete_bar(good) is True
    # the marker without a parseable evolution still declines
    assert meets_obsolete_bar(
        ("subsumes the effect",)) is False
    # an unparseable-symbol evolution declines (empty symbols)
    assert meets_obsolete_bar(
        ("proven evolution:  -> ; subsumes the effect",)) is False


def test_rr28_11_lsp_runners_survive_surrogate_laden_source():
    """RR28-11 (fails pre-fix): all three runners wrote source with
    strict utf-8 — house text carries lone surrogates for any
    non-UTF-8 byte (RR17-46 surrogateescape decode), so the DEFAULT
    syntax check crashed with UnicodeEncodeError on exactly the files
    that most need the honest 'not checked' degradation. The writes
    escape the same way and the belts widened."""
    import tempfile
    from pathlib import Path
    from capybase.adapters.lsp import PyrightRunner, RustAnalyzerRunner

    src = "x = '\udce9'\n"
    r = PyrightRunner(pyright_path="/bin/true")
    d = r.check(src, path="m.py", repo_root=_ISOLATED_REPO)
    assert d.checked is False  # /bin/true emits no JSON — declined, no raise

    r2 = RustAnalyzerRunner(rust_analyzer_path="/bin/true")
    d2 = r2.check(src.replace("x", "fn"), path="m.rs", repo_root=_ISOLATED_REPO)
    assert d2.tool == "rust-analyzer"  # no raise either way

    # the cargo route (the target-file write): a manifest-bearing root
    tmp = Path(tempfile.mkdtemp())
    (tmp / "Cargo.toml").write_text(
        "[package]\nname = 'x'\nversion = '0.1.0'\n")
    r3 = RustAnalyzerRunner(rust_analyzer_path="/bin/true",
                            cargo_path="/bin/true", timeout=10)
    d3 = r3.check("fn m() { let s = '\udce9'; }\n",
                  path=str(tmp / "src" / "main.rs"), repo_root=str(tmp))
    assert d3.tool == "cargo"  # the write succeeded, cargo ran — no raise


def test_rr28_24_diff_symbol_outranks_none_and_scores_full(tmp_path):
    """RR28-24 (fails pre-fix): the method-rank table never learned
    diff_symbol — rank .get() returned 0, so a series whose region
    matches are ALL diff-symbol matches reported 'none' beside a
    NON-EMPTY future_source_commits_touching_region, and the
    confidence spine credited the TIGHTEST detector 0.0 (below the
    subject heuristic's 0.35)."""
    from capybase.git_backend import GitBackend
    from capybase.history import (HistoryQueryService, RebasePlan,
                                  RegionKey, ReplayCommit)
    from capybase.history_confidence import _DETECTION_SCORE
    from tests.conftest import git

    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    body = [f"line{i}" for i in range(10)]
    (repo / "cfg.py").write_text("\n".join(body) + "\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-q", "-m", "base")
    base = git(repo, "rev-parse", "HEAD").stdout.strip()
    body[0] = "line0-edited"
    (repo / "cfg.py").write_text("\n".join(body) + "\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-q", "-m", "edit line 0")
    current = git(repo, "rev-parse", "HEAD").stdout.strip()
    # the future commit edits a line FAR outside the region whose
    # changed content NAMES the region symbol (the RR18-10 rescue)
    body[2] = "def handle_connection(x): return x"
    (repo / "cfg.py").write_text("\n".join(body) + "\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-q", "-m", "generic change")
    future = git(repo, "rev-parse", "HEAD").stdout.strip()

    gb = GitBackend(str(repo))
    plan = RebasePlan(
        source_commits=[
            ReplayCommit(oid=current, parent_oid=base, subject="edit",
                         body_summary="", touched_files=["cfg.py"],
                         diffstat={}, patch_id="", index=0),
            ReplayCommit(oid=future, parent_oid=current, subject="generic",
                         body_summary="", touched_files=["cfg.py"],
                         diffstat={}, patch_id="", index=1)],
        target_base_oid=base, target_tip_oid=base,
        source_tip_oid=future, created_at="now")
    qs = HistoryQueryService(plan, git=gb)
    from types import SimpleNamespace
    ctx = qs.for_conflict(
        SimpleNamespace(path="cfg.py"), replayed_commit_oid=current,
        region_key=RegionKey(
            path="cfg.py", language="python", kind="function",
            name="handle_connection", enclosing_node_type="function",
            start_line=200, end_line=210, structural_hash=""))
    assert ctx.future_source_commits_touching_region, "the match exists"
    assert ctx.region_detection_method == "diff_symbol"  # pre-fix: "none"
    # the confidence spine credits it fully
    assert _DETECTION_SCORE["diff_symbol"] == 1.0
    assert _DETECTION_SCORE["diff_symbol"] > _DETECTION_SCORE["heuristic"]


def test_rr28_25_rearrangement_counts_as_one_sided():
    """RR28-25 (fails pre-fix): a replayed-side REARRANGEMENT of
    byte-identical entities passed the body-granular counterpart test
    with zero (every swapped entity has a current-side counterpart)
    and the vanish-guard saw nothing — the reassembly splices into
    the CURRENT arrangement, so the replayed commit's reorder silently
    vanished from a shipped candidate. The matched entities' replayed
    ORDER must be a subsequence of their current order."""
    from capybase.oversized import one_sided_replayed_bytes

    cur = ("int alpha() { return 1; }\n"
           "int beta() { return 2; }\n"
           "int gamma() { return 3; }\n")
    rep = ("int beta() { return 2; }\n"
           "int alpha() { return 1; }\n"
           "int gamma() { return 33; }\n")
    n = one_sided_replayed_bytes(cur, rep, "c")
    # gamma's edited body counts (the old leg) AND the swapped
    # alpha+beta arrangement counts (the new leg)
    assert n >= len("int alpha() { return 1; }\n"
                    "int beta() { return 2; }\n"), n

    # controls: same order counts nothing; a current-side INSERTION
    # between matched entities is not drift
    same = "int alpha() { return 1; }\nint beta() { return 2; }\n"
    assert one_sided_replayed_bytes(same, same, "c") == 0
    cur_ins = ("int alpha() { return 1; }\n"
               "int NEW() { return 9; }\n"
               "int beta() { return 2; }\n")
    rep2 = "int alpha() { return 1; }\nint beta() { return 2; }\n"
    assert one_sided_replayed_bytes(cur_ins, rep2, "c") == 0


# NEVER pin a bare /tmp repo/cwd: git then creates /tmp/.git and
# pollutes the host's shared tmp ancestry for unrelated tooling.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
