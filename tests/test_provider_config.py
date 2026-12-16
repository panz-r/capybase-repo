"""Provider config: the canonical endpoint mechanism for live runs.

Covers the contract in src/capybase/provider_config.py:

- provider JSONs live OUTSIDE the repo (<config_dir>/providers/<name>.json)
  and bundle host+model for the LLM, an optional SEPARATE embeddings
  host+model, and the REQUIRED calibration profile reference;
- resolution precedence per field: CLI flag → env var → provider file;
- no fallbacks: a run with no endpoint source, or without a calibration
  profile, is an ERROR — profiles are never auto-created or substituted;
- calibration profiles carry no host info and may be REUSED against a
  different host or model (apply_profile force semantics).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from capybase.calibration_profile import ModelProfile, apply_profile
from capybase.config import Config
from capybase.provider_config import (
    ProviderError,
    apply_to_config,
    profile_path_for,
    providers_dir,
    resolve_provider,
)


def _write_profile(config_dir: Path, name: str, model: str = "test-model") -> Path:
    p = profile_path_for(name, config_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    ModelProfile(model=model, max_tokens=1234, json_mode=True,
                 generation_timeout_seconds=99).save(p)
    return p


def _write_provider(config_dir: Path, name: str, **overrides) -> Path:
    d = providers_dir(config_dir)
    d.mkdir(parents=True, exist_ok=True)
    doc = {
        "profile": "e2b",
        "llm": {"base_url": "http://server-a.example:8086/v1", "model": "chat"},
    }
    doc.update(overrides)
    p = d / f"{name}.json"
    p.write_text(json.dumps(doc))
    return p


def _no_env() -> dict[str, str]:
    # Strip the ambient environment so tests never inherit a real endpoint.
    return {k: "" for k in (
        "CAPYBASE_PROVIDER", "CAPYBASE_BASE_URL", "CAPYBASE_MODEL",
        "CAPYBASE_API_KEY", "CAPYBASE_PROFILE",
    )}


# --- file loading ---------------------------------------------------------

def test_provider_file_nested_and_flat_forms(tmp_path: Path, real_profile_loader) -> None:
    _write_profile(tmp_path, "e2b")
    nested = _write_provider(tmp_path, "nested")
    flat = providers_dir(tmp_path) / "flat.json"
    flat.write_text(json.dumps({
        "profile": "e2b",
        "base_url": "http://server-b.example:9000/v1",
        "model": "m",
    }))

    r = resolve_provider(provider=str(nested), environ={}, config_dir=tmp_path)
    assert r.provider.base_url == "http://server-a.example:8086/v1"
    assert r.provider.model == "chat"
    assert r.provider.profile == "e2b"

    r2 = resolve_provider(provider="flat", environ={}, config_dir=tmp_path)
    assert r2.provider.base_url == "http://server-b.example:9000/v1"
    assert r2.provider.model == "m"


def test_provider_by_name_and_by_path(tmp_path: Path, real_profile_loader) -> None:
    _write_profile(tmp_path, "e2b")
    p = _write_provider(tmp_path, "acme")
    by_name = resolve_provider(provider="acme", environ={}, config_dir=tmp_path)
    by_path = resolve_provider(provider=str(p), environ={}, config_dir=tmp_path)
    assert by_name.provider.base_url == by_path.provider.base_url
    assert str(by_name.profile_path) == str(by_path.profile_path)


# --- precedence: CLI > env > file ------------------------------------------

def test_cli_overrides_env_overrides_file(tmp_path: Path, real_profile_loader) -> None:
    _write_profile(tmp_path, "e2b")
    _write_provider(tmp_path, "acme")
    env = {**_no_env(), "CAPYBASE_BASE_URL": "http://env.example/v1",
           "CAPYBASE_MODEL": "env-model"}

    r_env = resolve_provider(provider="acme", environ=env, config_dir=tmp_path)
    assert r_env.provider.base_url == "http://env.example/v1"
    assert r_env.provider.model == "env-model"
    assert r_env.provider.profile == "e2b"  # file value stands
    assert r_env.provider.provenance["base_url"] == "env"

    r_cli = resolve_provider(
        provider="acme", base_url="http://cli.example/v1", model="cli-model",
        environ=env, config_dir=tmp_path,
    )
    assert r_cli.provider.base_url == "http://cli.example/v1"
    assert r_cli.provider.model == "cli-model"
    assert r_cli.provider.provenance["base_url"] == "cli"


# --- hard refusals (the no-fallback contract) ------------------------------

def test_no_endpoint_configured_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ProviderError, match="no model endpoint configured"):
        resolve_provider(environ=_no_env(), config_dir=tmp_path)


def test_missing_provider_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ProviderError, match="provider config not found"):
        resolve_provider(provider="nope", environ=_no_env(), config_dir=tmp_path)


def test_running_without_a_profile_is_an_error(tmp_path: Path) -> None:
    (providers_dir(tmp_path)).mkdir(parents=True, exist_ok=True)
    (providers_dir(tmp_path) / "acme.json").write_text(json.dumps({
        "llm": {"base_url": "http://x.example/v1", "model": "m"},
    }))
    with pytest.raises(ProviderError, match="profile is REQUIRED"):
        resolve_provider(provider="acme", environ=_no_env(), config_dir=tmp_path)


def test_missing_profile_file_is_never_auto_created(tmp_path: Path) -> None:
    _write_provider(tmp_path, "acme")  # references profile "e2b" — absent
    with pytest.raises(ProviderError, match="never auto-created"):
        resolve_provider(provider="acme", environ=_no_env(), config_dir=tmp_path)
    assert not profile_path_for("e2b", tmp_path).exists()


def test_incomplete_provider_is_an_error(tmp_path: Path) -> None:
    _write_profile(tmp_path, "e2b")
    (providers_dir(tmp_path)).mkdir(parents=True, exist_ok=True)
    (providers_dir(tmp_path) / "acme.json").write_text(json.dumps({
        "profile": "e2b", "llm": {"base_url": "http://x.example/v1"},
    }))
    with pytest.raises(ProviderError, match="llm.model is empty"):
        resolve_provider(provider="acme", environ=_no_env(), config_dir=tmp_path)


# --- embeddings on a different host ----------------------------------------

def test_embeddings_endpoint_passthrough(tmp_path: Path, real_profile_loader) -> None:
    _write_profile(tmp_path, "e2b")
    _write_provider(tmp_path, "acme", embeddings={
        "base_url": "http://embed.example:8085/v1", "model": "embed",
    })
    r = resolve_provider(provider="acme", environ=_no_env(), config_dir=tmp_path)
    cfg, _, _report = apply_to_config(Config(), r)
    assert cfg.memory.embeddings_base_url == "http://embed.example:8085/v1"
    assert cfg.memory.embeddings_model == "embed"
    assert cfg.model.base_url == "http://server-a.example:8086/v1"


# --- profile reuse across models (force semantics) --------------------------

def test_apply_profile_force_allows_model_reuse() -> None:
    prof = ModelProfile(model="gemma-old", max_tokens=777,
                        generation_timeout_seconds=42)
    cfg = Config()
    cfg.model.model = "gemma-new"

    # Ambient (orchestrator) path: name mismatch → ignored.
    new_cfg, overridden = apply_profile(cfg.model, prof)
    assert overridden == [] and new_cfg.max_tokens != 777

    # Explicit (provider) path: mismatch is intentional reuse → applied.
    new_cfg2, overridden2 = apply_profile(cfg.model, prof, force=True)
    assert new_cfg2.max_tokens == 777
    assert "max_tokens" in overridden2


def test_apply_to_config_sets_endpoint_and_profile_knobs(tmp_path: Path, real_profile_loader) -> None:
    _write_profile(tmp_path, "e2b")
    _write_provider(tmp_path, "acme")
    r = resolve_provider(provider="acme", environ=_no_env(), config_dir=tmp_path)
    cfg, knobs, _report = apply_to_config(Config(), r)
    assert cfg.model.base_url == "http://server-a.example:8086/v1"
    assert cfg.model.model == "chat"
    assert cfg.model.max_tokens == 1234  # from the profile (forced)
    assert cfg.model.generation_timeout_seconds == 99
    assert "max_tokens" in knobs


def test_api_key_env_indirection(tmp_path: Path, real_profile_loader) -> None:
    _write_profile(tmp_path, "e2b")
    _write_provider(tmp_path, "acme")
    (providers_dir(tmp_path) / "acme.json").write_text(json.dumps({
        "profile": "e2b",
        "llm": {"base_url": "http://server-a.example:8086/v1",
                "model": "chat", "api_key_env": "ACME_KEY"},
    }))
    r = resolve_provider(
        provider="acme", environ={**_no_env(), "ACME_KEY": "sekrit"},
        config_dir=tmp_path,
    )
    assert r.provider.api_key == "sekrit"
    assert r.provider.provenance["api_key"] == "env:ACME_KEY"


def test_describe_mentions_endpoint_and_profile(tmp_path: Path, real_profile_loader) -> None:
    _write_profile(tmp_path, "e2b")
    _write_provider(tmp_path, "acme", embeddings={
        "base_url": "http://embed.example:8085/v1", "model": "embed",
    })
    r = resolve_provider(provider="acme", environ=_no_env(), config_dir=tmp_path)
    d = r.provider.describe()
    assert "endpoint:" in d and "profile=e2b" in d and "embeddings=embed@" in d


def test_rr17_05_embeddings_provenance_names_its_own_source(
        tmp_path, real_profile_loader):
    """RR17-05: the embeddings fields' provenance cited the
    COMPLETION endpoint's source keys ('base_url'/'model') — a CLI
    base_url override named itself the origin of the embeddings URL
    while the value came from the provider FILE (probe pre-fix:
    "provider 't' (cli)" for a file-sourced embeddings endpoint);
    and the return annotation said a 2-tuple while the function
    returns (cfg, overridden, report) — every caller unpacks three.
    """
    import json
    from pathlib import Path
    from capybase.config import Config
    from capybase.provider_config import apply_to_config, resolve_provider

    provdir = tmp_path / "providers"
    provdir.mkdir()
    (provdir / "t.json").write_text(json.dumps({
        "name": "t", "base_url": "http://x/v1", "model": "chat",
        "api_key": "k",
        "embeddings_base_url": "http://emb/v1",
        "embeddings_model": "emb-model",
        "profile": "test",
    }))
    (tmp_path / "model_profile.test.json").write_text(json.dumps(
        {"model": "chat", "max_tokens": 100,
         "prompt": {"output_layout": "json_v6"}}))
    r = resolve_provider(provider="t", config_dir=tmp_path,
                         base_url="http://cli-override/v1")
    cfg = Config()
    # the annotation's arity (3) — static; the runtime unpack
    out = apply_to_config(cfg, r)
    assert len(out) == 3
    cfg2 = out[0]
    # the victim: the embeddings provenance names the FILE, not the
    # completion endpoint's cli override
    emb_src = cfg2.value_sources["memory.embeddings_base_url"]
    assert "(file:" in emb_src and "(cli)" not in emb_src, emb_src
    emb_model_src = cfg2.value_sources["memory.embeddings_model"]
    assert "(file:" in emb_model_src, emb_model_src
    # the completion endpoint keeps its own (cli) provenance
    assert "(cli)" in cfg2.value_sources["model.base_url"]


def test_an_arm_set_on_any_axis_keeps_the_environment_profile(
        tmp_path, monkeypatch, real_profile_loader):
    """The calibrated prompt section becomes the active profile only when
    the environment sets no prompt axis. The gate once listed six of the
    reader's eleven axes: a run that set only a later one had the section
    installed over the environment's profile while its banner named the
    environment arm."""
    import capybase.prompt_profile as pp

    provdir = tmp_path / "providers"
    provdir.mkdir()
    (provdir / "t.json").write_text(json.dumps({
        "name": "t", "base_url": "http://server-a.example:8086/v1",
        "model": "chat", "api_key": "k", "profile": "test",
    }))
    (tmp_path / "model_profile.test.json").write_text(json.dumps(
        {"model": "chat", "max_tokens": 100,
         "prompt": {"output_layout": "markdown_code"}}))
    for v in pp.PROMPT_ENV_AXES:
        monkeypatch.delenv(v, raising=False)
    pp.set_active_profile(None)
    try:
        r = resolve_provider(provider="t", environ=_no_env(),
                             config_dir=tmp_path)
        apply_to_config(Config(), r)
        assert (pp.active_profile().output_layout
                is pp.OutputLayout.MARKDOWN_CODE)

        monkeypatch.setenv("CAPYBASE_PROMPT_RETRY_SCHEDULE", "light")
        pp.set_active_profile(pp.profile_from_env())
        apply_to_config(Config(), r)
        active = pp.active_profile()
        assert active.retry_schedule is pp.RetrySchedule.LIGHT
        assert active.output_layout is not pp.OutputLayout.MARKDOWN_CODE
    finally:
        pp.set_active_profile(None)


def test_rr21_23_systemone_credential_provenance_recorded(
        tmp_path, real_profile_loader) -> None:
    """RR21-23 (fails pre-fix): apply_to_config copied
    systemone.api_key / api_key_env from the provider but recorded
    provenance only for base_url and model — the audit's most
    security-relevant values read as unrecorded defaults in
    `config explain` (probe pre-fix through the real
    resolve+apply flow: UNRECORDED for both), misleading an
    operator auditing an auth failure into thinking CORP_AI_KEY
    was ignored. The credentials now ride the same provenance as
    the endpoint they authenticate (the model.api_key sibling's
    law)."""
    _write_profile(tmp_path, "e2b")
    _write_provider(tmp_path, "acme", systemone={
        "base_url": "http://dec.example:8080/v1", "model": "dm",
        "api_key": "sk-x", "api_key_env": "CORP_AI_KEY"})
    r = resolve_provider(provider="acme", environ=_no_env(),
                         config_dir=tmp_path)
    cfg, _, _report = apply_to_config(Config(), r)
    src = cfg._value_sources
    for key in ("systemone.base_url", "systemone.model",
                "systemone.api_key", "systemone.api_key_env"):
        assert key in src, key
        assert "acme" in src[key]
    assert cfg.systemone.api_key == "sk-x"
    assert cfg.systemone.api_key_env == "CORP_AI_KEY"


def test_rr21_28_shell_exports_the_env_mappings_not_empty_keys(
        tmp_path, real_profile_loader):
    """RR21-28 (fails pre-fix; the report's auth-failure cascade
    CALIBRATED obs-false — _pick skips empty env values, so an
    exported CAPYBASE_API_KEY='' never overrides anything at
    resolve time): the real defects were the doctrine violation —
    --shell unconditionally exported CAPYBASE_API_KEY (empty string
    when the env mapping was unpopulated, against the module's own
    'exporting empty strings would look like a configured-but-broken
    override' law) — and the MISSING env mappings: api_key_env /
    systemone_api_key_env (the subshell's instructions for WHICH
    var to populate) never rode the output at all. The api_key_env
    mapping went away again later: nothing read the name back, so
    the export promised a fact no consumer consumed (the systemone
    mapping stays)."""
    import io
    import contextlib
    from types import SimpleNamespace as NS
    from capybase.cli import _run_provider
    import capybase.provider_config as pc
    _write_profile(tmp_path, "e2b")
    _write_provider(tmp_path, "fast", llm={
        "base_url": "https://api.gateway/v1", "model": "fast-model",
        "api_key_env": "FAST_GATEWAY_TOKEN"},
        systemone={"base_url": "http://d:8080/v1", "model": "dm",
                   "api_key_env": "SYSTEMONE_TOKEN"})
    old_dir = pc.providers_dir
    pc.providers_dir = lambda config_dir=None: tmp_path / "providers"
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = _run_provider(
                NS(provider_cmd="show", name="fast", shell=True))
    finally:
        pc.providers_dir = old_dir
    assert rc == 0
    out = buf.getvalue()
    # neither api_key_env mapping rides: nothing read either name
    # back (no reader in src/, scripts/, docs/ or hooks/), so the
    # export promised a fact no consumer consumed — the resolver reads
    # the provider's own value, never the exported name
    assert "CAPYBASE_API_KEY_ENV" not in out
    assert "CAPYBASE_SYSTEMONE_API_KEY_ENV" not in out
    # never an empty-string key export (the doctrine law)
    assert "CAPYBASE_SYSTEMONE_API_KEY=''" not in out
    assert "CAPYBASE_API_KEY=''" not in out
    # the populated key still exports (sk-local placeholder or real)
    assert any(l.startswith("export CAPYBASE_API_KEY=")
               and not l.endswith("=''") for l in out.splitlines())


def test_rr23_10_quiet_mutes_the_calibration_banner(
        tmp_path: Path, monkeypatch, capsys, real_profile_loader) -> None:
    """RR23-10 (fails pre-fix): -q/--quiet is a CONTRACT — porcelain
    hooks capture stderr and treat any byte on it as failure, so the
    INFORMATIONAL calibration banner (the provider application report)
    must not print under quiet. Without -q the banner still prints
    (the audit trail is the point of the line); error paths are
    unaffected either way."""
    import subprocess

    from capybase.cli import main

    prof = ModelProfile(model="chat", max_tokens=1234, json_mode=True,
                        generation_timeout_seconds=99,
                        avg_latency_ms=100.0,
                        probed_at="2026-06-26T00:00:00+00:00",
                        capybase_version="0.1.0", notes=["t"])
    prof.save(tmp_path / "model_profile.e2b.json")
    prov = tmp_path / "acme.json"
    prov.write_text(json.dumps({
        "profile": str(tmp_path / "model_profile.e2b.json"),
        "llm": {"base_url": "http://server-a.example:8086/v1",
                "model": "chat"}}))
    repo = tmp_path / "repo"
    repo.mkdir()

    def _git(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True,
                       capture_output=True)

    _git("init", "-q")
    _git("config", "user.email", "t@t")
    _git("config", "user.name", "t")
    (repo / "a.txt").write_text("a\n")
    _git("add", "-A")
    _git("commit", "-q", "-m", "init")
    for k, v in _no_env().items():
        monkeypatch.setenv(k, v)

    argv = ["--config", str(tmp_path), "--repo", str(repo),
            "--provider", str(prov), "inspect"]
    rc = main(["-q", *argv])
    assert rc == 1  # clean refusal (no rebase in progress), not a crash
    assert "calibration:" not in capsys.readouterr().err  # pre-fix: banner
    # control: without -q the banner is the audit trail and stays audible
    rc2 = main([*argv])
    assert rc2 == 1
    assert "calibration:" in capsys.readouterr().err


def test_rr23_11_retry_schedule_overwrite_carries_its_own_provenance() -> None:
    """RR23-11 (fails pre-fix): prompt.retry_schedule LIGHT/AGGRESSIVE
    overwrites policy.max_retries_per_unit AFTER the safety section —
    the overwritten value must wear the SCHEDULE's source, not the
    safety section's (the report's audit lie: the profile's safety
    section says 2, the schedule enforces 1, and `config explain`
    blamed the safety section for the 1) and not silence (no source
    recorded at all — read as the config default)."""
    from capybase.calibration_profile import (
        ModelProfile, PromptProfileSection, SafetyProfile,
    )
    from capybase.prompt_profile import PromptProfile, RetrySchedule
    from capybase.provider_config import (
        ProviderConfig, ResolvedProvider,
    )

    def _resolved(schedule, safety=None):
        kw = dict(
            model="chat", max_tokens=1234, json_mode=True,
            generation_timeout_seconds=99, avg_latency_ms=100.0,
            probed_at="2026-06-26T00:00:00+00:00",
            capybase_version="0.1.0",
            prompt=PromptProfileSection(
                profile=PromptProfile(retry_schedule=schedule)))
        if safety is not None:
            kw["safety"] = safety
        return ResolvedProvider(
            provider=ProviderConfig(
                base_url="http://s.example/v1", model="chat",
                profile="p"),
            profile=ModelProfile(**kw),
            profile_path=Path("/tmp/model_profile.p.json"))

    # the report's exact shape: a NON-default safety section setting 2,
    # then LIGHT enforcing 1 — provenance must name the schedule
    # (pre-fix: the stale safety-section source survived the overwrite)
    cfg = Config()
    cfg, _knobs, _report = apply_to_config(cfg, _resolved(
        RetrySchedule.LIGHT,
        SafetyProfile(max_retries_per_unit=2,
                      max_recovery_retries_per_unit=5)))
    assert cfg.policy.max_retries_per_unit == 1
    src = cfg.value_sources["policy.max_retries_per_unit"]
    assert "prompt.retry_schedule" in src and "light" in src
    # the sibling knobs the schedule did NOT touch keep the safety
    # section's provenance (the calibration-profile source)
    rec_src = cfg.value_sources["policy.max_recovery_retries_per_unit"]
    assert "prompt.retry_schedule" not in rec_src
    assert rec_src.startswith("calibration profile")

    # AGGRESSIVE with NO safety section: the schedule is the sole
    # writer — its source must exist (pre-fix: the key was absent,
    # so explain read the schedule's 3 as the config default)
    cfg2 = Config()
    cfg2, _knobs2, _report2 = apply_to_config(
        cfg2, _resolved(RetrySchedule.AGGRESSIVE))
    assert cfg2.policy.max_retries_per_unit == 3
    assert "prompt.retry_schedule" in cfg2.value_sources[
        "policy.max_retries_per_unit"] and \
        "aggressive" in cfg2.value_sources[
        "policy.max_retries_per_unit"]

    # control: STANDARD never touches the value or its provenance —
    # the safety section's word stands
    cfg3 = Config()
    cfg3, _knobs3, _report3 = apply_to_config(cfg3, _resolved(
        RetrySchedule.STANDARD,
        SafetyProfile(max_retries_per_unit=4)))
    assert cfg3.policy.max_retries_per_unit == 4
    assert cfg3.value_sources[
        "policy.max_retries_per_unit"].startswith("calibration profile")
    assert "prompt.retry_schedule" not in cfg3.value_sources[
        "policy.max_retries_per_unit"]


def test_the_embeddings_calibration_records_what_it_sets() -> None:
    """The profile's embeddings calibration writes three memory keys. The
    policy keys a few lines below it record where their value came from,
    and these three did not: a user's own memory.embedding_min_similarity
    was overwritten by the profile's, and `config explain` reported the
    profile's value as the config's own."""
    from capybase.calibration_profile import ModelProfile, PromptProfileSection
    from capybase.prompt_profile import PromptProfile, RetrySchedule
    from capybase.provider_config import ProviderConfig, ResolvedProvider

    def _resolved(**embeddings) -> ResolvedProvider:
        return ResolvedProvider(
            provider=ProviderConfig(
                base_url="http://s.example/v1", model="chat", profile="p"),
            profile=ModelProfile(
                model="chat", max_tokens=1234, json_mode=True,
                generation_timeout_seconds=99, avg_latency_ms=100.0,
                probed_at="2026-06-26T00:00:00+00:00",
                capybase_version="0.1.0",
                prompt=PromptProfileSection(
                    profile=PromptProfile(retry_schedule=RetrySchedule.STANDARD)),
                **embeddings),
            profile_path=Path("/tmp/model_profile.p.json"))

    cfg = Config()
    cfg.memory.embedding_min_similarity = 0.7       # the user's own
    cfg, _knobs, _report = apply_to_config(cfg, _resolved(
        embedding_min_similarity=0.42,
        embedding_calibration={"alpha": 0.9},
        fusion_method="dbsf"))
    assert cfg.memory.embedding_min_similarity == pytest.approx(0.42)
    assert cfg.memory.embedding_calibration == {"alpha": 0.9}
    assert cfg.memory.fusion_method == "dbsf"
    for key in ("memory.embedding_min_similarity",
                "memory.embedding_calibration",
                "memory.fusion_method"):
        assert cfg.value_sources[key].startswith("calibration profile"), key
        assert "chat" in cfg.value_sources[key], key

    # a profile that carries none of the three values records none: the
    # floor has an absent form now, and it leaves the config's own value
    # standing (the test below holds that law).
    bare, _knobs, _report = apply_to_config(Config(), _resolved())
    assert "memory.embedding_calibration" not in bare.value_sources
    assert "memory.fusion_method" not in bare.value_sources
    assert "memory.embedding_min_similarity" not in bare.value_sources


def test_a_profile_that_omits_the_floor_overrides_nothing() -> None:
    """A profile file that omits retrieval.embedding_min_similarity loaded
    with the floor's default, and the provider path wrote that default
    over a user's own memory.embedding_min_similarity on every run,
    recording it as the profile's. An absent key states no floor now: the
    config keeps its own value. A profile built without one states the
    same, and a stated floor still overrides and is recorded."""
    from capybase.calibration_profile import ModelProfile, PromptProfileSection
    from capybase.prompt_profile import PromptProfile, RetrySchedule
    from capybase.provider_config import ProviderConfig, ResolvedProvider

    def _resolved(profile: ModelProfile) -> ResolvedProvider:
        return ResolvedProvider(
            provider=ProviderConfig(
                base_url="http://s.example/v1", model="chat", profile="p"),
            profile=profile, profile_path=Path("/tmp/model_profile.p.json"))

    def _built(**kw) -> ModelProfile:
        return ModelProfile(
            model="chat", max_tokens=1234, json_mode=True,
            generation_timeout_seconds=99, avg_latency_ms=100.0,
            probed_at="2026-06-26T00:00:00+00:00",
            capybase_version="0.1.0",
            prompt=PromptProfileSection(
                profile=PromptProfile(retry_schedule=RetrySchedule.STANDARD)),
            **kw)

    cfg = Config()
    cfg.memory.embedding_min_similarity = 0.7       # the user's own
    cfg, _knobs, _report = apply_to_config(cfg, _resolved(_built()))
    assert cfg.memory.embedding_min_similarity == pytest.approx(0.7)
    assert "memory.embedding_min_similarity" not in cfg.value_sources

    # the loader is where the absent key used to turn into the default
    d = _built().to_dict()
    del d["retrieval"]["embedding_min_similarity"]
    del d["embedding_min_similarity"]
    loaded = ModelProfile.from_dict(d)
    assert loaded.embedding_min_similarity is None
    assert loaded.problems() == []
    cfg = Config()
    cfg.memory.embedding_min_similarity = 0.7
    cfg, _knobs, _report = apply_to_config(cfg, _resolved(loaded))
    assert cfg.memory.embedding_min_similarity == pytest.approx(0.7)
    assert "memory.embedding_min_similarity" not in cfg.value_sources

    cfg, _knobs, _report = apply_to_config(
        Config(), _resolved(_built(embedding_min_similarity=0.42)))
    assert cfg.memory.embedding_min_similarity == pytest.approx(0.42)
    assert "memory.embedding_min_similarity" in cfg.value_sources


def test_the_audit_report_names_what_applied() -> None:
    """The provider's audit report listed the safety section always, though
    a default section applies nothing; gated its embeddings name on the
    flag alone while the floor was written whatever the flag said; and
    named two of the four policy keys the safety section writes. The
    report is what the run reads back: each name and each key follows
    what applied."""
    from capybase.calibration_profile import (
        ModelProfile,
        PromptProfileSection,
        SafetyProfile,
    )
    from capybase.prompt_profile import PromptProfile, RetrySchedule
    from capybase.provider_config import ProviderConfig, ResolvedProvider

    def _resolved(**extra) -> ResolvedProvider:
        return ResolvedProvider(
            provider=ProviderConfig(
                base_url="http://s.example/v1", model="chat", profile="p"),
            profile=ModelProfile(
                model="chat", max_tokens=1234, json_mode=True,
                generation_timeout_seconds=99, avg_latency_ms=100.0,
                probed_at="2026-06-26T00:00:00+00:00",
                capybase_version="0.1.0",
                prompt=PromptProfileSection(
                    profile=PromptProfile(retry_schedule=RetrySchedule.STANDARD)),
                **extra),
            profile_path=Path("/tmp/model_profile.p.json"))

    # no safety section, or a default one: nothing of it applied
    for safety in (None, SafetyProfile()):
        _cfg, _knobs, report = apply_to_config(Config(), _resolved())
        assert "safety" not in report["sections"], report["sections"]
    # the embeddings floor is named when a profile states one, and is
    # not applied, so not named, from a profile that states none
    assert "embeddings" not in apply_to_config(
        Config(), _resolved())[2]["sections"]
    assert "embeddings" in apply_to_config(
        Config(), _resolved(embedding_min_similarity=0.42))[2]["sections"]

    # a safety section that sets a value: named, with each key it wrote
    _cfg, knobs, report = apply_to_config(Config(), _resolved(
        safety=SafetyProfile(max_retries_per_unit=3)))
    assert "safety" in report["sections"]
    for key in ("safety.max_retries_per_unit",
                "safety.max_critic_retries_per_unit",
                "safety.max_recovery_retries_per_unit",
                "safety.critic_confidence_escalate_threshold"):
        assert key in report["overridden_knobs"], key
    assert report["overridden_knobs"] == list(knobs)


def test_half_configured_embeddings_endpoint_is_refused(
        tmp_path, real_profile_loader) -> None:
    """A provider file that sets only one half of the embeddings endpoint
    (base_url without model, or model without base_url) must be refused
    with ProviderError naming both fields, matching the systemone rule."""
    _write_profile(tmp_path, "e2b")
    _write_provider(
        tmp_path, "url-only",
        embeddings={"base_url": "http://embed.example:8085/v1"})
    with pytest.raises(ProviderError) as exc1:
        resolve_provider(
            provider="url-only", environ=_no_env(), config_dir=tmp_path)
    assert "base_url" in str(exc1.value) and "model" in str(exc1.value)

    _write_provider(
        tmp_path, "model-only",
        embeddings={"model": "embed-v1"})
    with pytest.raises(ProviderError) as exc2:
        resolve_provider(
            provider="model-only", environ=_no_env(), config_dir=tmp_path)
    assert "base_url" in str(exc2.value) and "model" in str(exc2.value)

    # Control: both set or neither set resolves cleanly.
    _write_provider(
        tmp_path, "both-set",
        embeddings={"base_url": "http://embed.example:8085/v1",
                    "model": "embed-v1"})
    r = resolve_provider(
        provider="both-set", environ=_no_env(), config_dir=tmp_path)
    assert r.provider.embeddings_base_url == "http://embed.example:8085/v1"
    assert r.provider.embeddings_model == "embed-v1"

