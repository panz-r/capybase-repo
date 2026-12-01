import json

from capybase.config import Config
from capybase.journal import Journal
from capybase.session import SessionPaths


def test_journal_appends_events(tmp_path):
    paths = SessionPaths("sess1", tmp_path)
    j = Journal(paths)
    j.emit("session_started", {"mode": "test"})
    j.emit("conflict_detected", {"path": "a.py"}, step_index=1, path="a.py")
    events = j.read_events()
    assert len(events) == 2
    assert events[0].event_type == "session_started"
    assert events[0].seq == 1
    assert events[1].seq == 2
    assert events[1].step_index == 1
    assert events[1].path == "a.py"


def test_journal_artifacts(tmp_path):
    paths = SessionPaths("sess2", tmp_path)
    j = Journal(paths)
    p = j.write_artifact(paths.prompts, "u1.txt", "hello")
    assert p.exists()
    assert p.read_text() == "hello"


def test_config_load_defaults():
    cfg = Config()
    assert cfg.model.model == "vibethink"
    # supported_conflict_types is NOT a config key: the mode set is fixed in
    # capybase.policy.SUPPORTED_CONFLICT_MODES (the key was removed after the
    # s27-68/71 stale-pin regression, where a shipped toml silently disabled
    # add/add and modify/delete for config-file loads).
    assert not hasattr(cfg.policy, "supported_conflict_types")
    from capybase.policy import SUPPORTED_CONFLICT_MODES

    assert SUPPORTED_CONFLICT_MODES == frozenset({"UU", "AA", "AU", "UA"})
    assert cfg.tests.pre_continue == "pytest"
    assert cfg.journal.enabled is True


def test_config_load_from_file(tmp_path):
    toml = tmp_path / "capybase.toml"
    toml.write_text(
        '[model]\nmodel = "custom"\nsamples = 3\n\n[policy]\nmax_retries_per_unit = 5\n'
    )
    cfg = Config.load(toml)
    assert cfg.model.model == "custom"
    assert cfg.model.samples == 3
    assert cfg.policy.max_retries_per_unit == 5
    assert cfg.source_path == str(toml)


def test_config_tolerates_pre_removal_supported_conflict_types(tmp_path):
    """Configs written before the key's removal must still load: the stale
    key is silently dropped (not honored, not an error) — an error here
    would break every existing checkout's capybase.toml on upgrade."""
    toml = tmp_path / "capybase.toml"
    toml.write_text(
        '[policy]\nsupported_conflict_types = ["UU"]\nmax_retries_per_unit = 7\n'
    )
    cfg = Config.load(toml)
    assert cfg.policy.max_retries_per_unit == 7
    assert not hasattr(cfg.policy, "supported_conflict_types")


def test_journal_events_are_json_serializable(tmp_path):
    paths = SessionPaths("sess3", tmp_path)
    j = Journal(paths)
    j.emit("tests_finished", {"stdout_tail": "abc"})
    line = paths.journal.read_text().splitlines()[0]
    obj = json.loads(line)
    assert obj["event_type"] == "tests_finished"
    assert "timestamp" in obj


# ---------------------------------------------------------------------------
# FR1a — store_comment_artifact (content-addressed comment-pass artifacts)
# ---------------------------------------------------------------------------


def test_store_comment_artifact_is_content_addressed(tmp_path):
    """Identical content → same key (dedup); different content → different key."""
    from capybase.session import SessionPaths
    from capybase.journal import Journal
    p = SessionPaths("fr1a", tmp_path)
    p.mkdirs()
    j = Journal(p)
    key1, path1 = j.store_comment_artifact("prompt", "hello world")
    key2, path2 = j.store_comment_artifact("prompt", "hello world")
    key3, path3 = j.store_comment_artifact("prompt", "different content")
    assert key1 == key2  # same content → same key
    assert path1 == path2  # same path (dedup)
    assert key1 != key3  # different content → different key
    assert path1.exists() and path3.exists()


def test_store_comment_artifact_kind_subdir(tmp_path):
    """Each kind gets its own subdir under comment_artifacts/."""
    from capybase.session import SessionPaths
    from capybase.journal import Journal
    p = SessionPaths("fr1a2", tmp_path)
    p.mkdirs()
    j = Journal(p)
    j.store_comment_artifact("prompt", "a")
    j.store_comment_artifact("response", "b")
    j.store_comment_artifact("ledger", "c")
    assert (p.comment_artifacts / "prompt").is_dir()
    assert (p.comment_artifacts / "response").is_dir()
    assert (p.comment_artifacts / "ledger").is_dir()


def test_store_comment_artifact_custom_ext(tmp_path):
    """JSON artifacts use .json ext; text artifacts use .txt."""
    from capybase.session import SessionPaths
    from capybase.journal import Journal
    p = SessionPaths("fr1a3", tmp_path)
    p.mkdirs()
    j = Journal(p)
    key, path = j.store_comment_artifact("jury_verdict", '{"v":"ok"}', ext="json")
    assert path.suffix == ".json"
    assert path.read_text() == '{"v":"ok"}'


def test_store_comment_artifact_returns_key_for_replay(tmp_path):
    """The returned key is the sha256 prefix — the replay key for the jury."""
    import hashlib
    from capybase.session import SessionPaths
    from capybase.journal import Journal
    p = SessionPaths("fr1a4", tmp_path)
    p.mkdirs()
    j = Journal(p)
    content = "the frozen code buffer"
    expected = hashlib.sha256(content.encode()).hexdigest()[:16]
    key, _ = j.store_comment_artifact("frozen_code", content)
    assert key == expected


def test_session_paths_has_comment_artifacts(tmp_path):
    """SessionPaths exposes comment_artifacts alongside prompts/responses."""
    from capybase.session import SessionPaths
    p = SessionPaths("fr1a5", tmp_path)
    assert hasattr(p, "comment_artifacts")
    assert p.comment_artifacts.name == "comment_artifacts"
    p.mkdirs()
    assert p.comment_artifacts.exists()


def test_shipped_toml_has_no_supported_conflict_types_key():
    """s27-73 flipped by the key's removal: the defect class was the SHIPPED
    capybase.toml pinning a stale narrower supported set, silently disabling
    modes for config-file loads (eval harnesses bypass the file, CLI runs do
    not — s27-68/71). The key no longer exists in the format at all; this
    test locks its absence so neither the template nor a doc example can
    resurrect it."""
    import tomllib
    from pathlib import Path
    toml = Path(__file__).resolve().parent.parent / "capybase.toml"
    data = tomllib.loads(toml.read_text())
    assert "supported_conflict_types" not in data.get("policy", {}), (
        "supported_conflict_types returned to capybase.toml — the mode set is "
        "fixed in capybase.policy.SUPPORTED_CONFLICT_MODES; a config pin here "
        "silently disables modes for config-file loads (s27-68/71)")
    # And the shipped template keeps the fixed set documented at its new home.
    assert "SUPPORTED_CONFLICT_MODES" in toml.read_text() or "policy.py" in toml.read_text()


def test_rr18_01_a_resumed_journal_continues_the_seq(tmp_path):
    """RR18-01 (fails pre-fix): a fresh Journal on a resumed
    session's paths restarted _seq at 1 and appended events whose
    (session_id, seq) identity collided with the prior run's —
    harvest_metrics dedups on that key (first occurrence wins) and
    silently dropped the entire post-resume history; policy_v1's
    label join overwrote on the shared key. The constructor now
    continues after the highest seq already on disk."""
    from capybase.journal import Journal
    from capybase.session import SessionPaths
    import json
    paths = SessionPaths("s-resume", repo_root=tmp_path)
    j1 = Journal(paths)
    j1.emit("started")
    j1.emit("step")
    # the resumed run's fresh Journal on the SAME paths
    j2 = Journal(paths)
    first = j2.emit("resumed_step")
    assert first.seq == 3                     # pre-fix: 1
    seqs = [json.loads(ln)["seq"] for ln in
            paths.journal.read_text().splitlines()]
    assert seqs == [1, 2, 3]                  # pre-fix: [1, 2, 1]
    # a brand-new session (no journal yet) still starts at 1
    j3 = Journal(SessionPaths("s-fresh", repo_root=tmp_path))
    assert j3.emit("first").seq == 1


def test_rr23_22_a_vanished_or_refused_journal_reads_as_empty(tmp_path):
    """RR23-22 (fails pre-fix): read_events checked exists() then
    read the file bare — a journal unlinked or chmod-refused in the
    window between the two (scratch eviction, rotation, permission
    changes) raised an unhandled OSError through `capybase status`
    and the advisory monitors (probe pre-fix: PermissionError),
    while every EXTERNAL reader of the same file already degrades
    to []. The core reader now holds the same parity."""
    import os

    paths = SessionPaths("s1", tmp_path)
    j = Journal(paths)
    j.emit("session_started", {})   # a real, valid journal line
    # a healthy read still sees the events (control)
    assert len(j.read_events()) == 1
    # the refused read: exists() True, read forbidden
    os.chmod(j.paths.journal, 0o000)
    try:
        assert j.read_events() == []          # pre-fix: raises
    finally:
        os.chmod(j.paths.journal, 0o644)
    # the vanished read: exists() True, then the file disappears
    # inside the window — simulated by removing before the read
    j.paths.journal.unlink()
    assert j.read_events() == []


def test_rr23_23_concurrent_artifact_writers_never_collide(tmp_path):
    """RR23-23 (fails pre-fix): write_artifact's tmp name was
    DETERMINISTIC (`<target>.tmp`) — two workers writing one target
    (shared verification buffers, a retry overwriting an attempt
    buffer) collided on the identical tmp path: one os.replace
    consumed the name and the other raised FileNotFoundError, or a
    half-written payload replaced a finished one — a torn forensic
    buffer, the exact loss the s27-85 atomic law exists to prevent.
    The tmp name is now writer-unique (pid + monotonic_ns): each
    writer renames its OWN file, the target always holds ONE
    writer's whole payload."""
    import re as _re
    import threading
    import time as _time
    from pathlib import Path
    from unittest.mock import patch

    paths = SessionPaths("s1", tmp_path)
    j = Journal(paths)
    art = tmp_path / "art"
    art.mkdir()

    # both writers hold their tmp file SIMULTANEOUSLY (the window
    # the deterministic name cannot survive)
    both_in_window = threading.Barrier(2, timeout=10)
    real_write_text = Path.write_text

    def slow_write_text(self, data, *a, **k):
        if self.name.endswith(".tmp"):
            both_in_window.wait()
            _time.sleep(0.05)
        return real_write_text(self, data, *a, **k)

    errors: list = []

    def worker(n):
        try:
            j.write_artifact(art, "shared.log", f"worker-{n}-content")
        except Exception as e:  # noqa: BLE001 — the collision itself
            errors.append(e)

    with patch.object(Path, "write_text", slow_write_text):
        ts = [threading.Thread(target=worker, args=(i,))
              for i in (1, 2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    assert errors == []            # pre-fix: FileNotFoundError
    content = (art / "shared.log").read_text()
    # one writer's WHOLE payload — never a torn interleave
    assert _re.fullmatch(r"worker-[12]-content", content), content
    # no stale tmp left behind by either writer
    assert list(art.glob("*.tmp")) == []


def test_journal_serializes_models_carrying_lone_surrogates(tmp_path):
    """Non-UTF-8 bytes ride through the pipeline as lone surrogates
    (surrogateescape). Pydantic's JSON serializer rejects them, so
    emitting an event or storing a candidate or validation result that
    carries file text raised out of the resolve loop. Each surrogate is
    demoted to a visible escape and the stored JSON reads back cleanly."""
    from capybase.conflict_model import (
        CandidateResolution,
        VerificationFailure,
        VerificationResult,
    )

    paths = SessionPaths("carrier-json", tmp_path)
    j = Journal(paths)

    cand = CandidateResolution(
        candidate_id="cand-1",
        unit_id="u:1",
        model_name="m",
        prompt_version="v1",
        resolved_text='char *s = "caf\udcff"; // \ud800',
        explanation="kept \udce9",
    )
    val = VerificationResult(
        candidate_id="cand-1",
        unit_id="u:1",
        passed=False,
        resolved_text='char *s = "caf\udcff";',
        hard_failures=[
            VerificationFailure(
                validator="build",
                code="compile_error",
                message="err in caf\udcff.c",
            ),
        ],
    )

    cand_path = j.store_candidate(cand)
    val_path = j.store_validation(val)
    j.emit(
        "unit_resolved",
        {"msg": "caf\udcff", "key_\udce9": ["item_\udc80"]},
        path="src/caf\udcff.c",
    )

    cand_back = CandidateResolution.model_validate_json(
        cand_path.read_text(encoding="utf-8"))
    val_back = VerificationResult.model_validate_json(
        val_path.read_text(encoding="utf-8"))
    events = j.read_events()

    assert cand_back.resolved_text == 'char *s = "caf\\xff"; // \\ud800'
    assert cand_back.explanation == "kept \\xe9"
    assert val_back.resolved_text == 'char *s = "caf\\xff";'
    assert val_back.hard_failures[0].message == "err in caf\\xff.c"
    assert len(events) == 1
    assert events[0].path == "src/caf\\xff.c"
    assert events[0].payload == {
        "msg": "caf\\xff",
        "key_\\xe9": ["item_\\x80"],
    }


def test_journal_clean_models_keep_pydantic_json_verbatim(tmp_path):
    """Models without lone surrogates still serialize through Pydantic's
    own JSON encoder with byte-identical output."""
    from capybase.conflict_model import CandidateResolution
    from capybase.journal import _model_json

    cand = CandidateResolution(
        candidate_id="cand-2",
        unit_id="u:2",
        model_name="m",
        prompt_version="v1",
        resolved_text="int café = 1;\n",
    )
    assert _model_json(cand) == cand.model_dump_json()
    assert _model_json(cand, indent=2) == cand.model_dump_json(indent=2)

