"""R35 FOLLOW-UPS — the registered residues of the Round-35 landing.

* R35FU-1 (RR35-34's residue): the run path never passed
  ``config_dir`` into ``resolve_provider`` — the calibrate seat's
  resolver honored ``--config DIR`` while the run path resolved
  providers AND profiles from the DEFAULT dir, so
  ``--config D calibrate --profile n`` + ``--config D run --profile n``
  still hard-refused on the profile the user just wrote (the
  divergence RR35-34's one-resolver fix left at the config-dir axis).
* R35FU-2 (RR35-20's unconstructible fixture): the positive-p90
  overlap fallback — ok=True with a POSITIVE conservative floor —
  was unreachable through the fixed corpus; a fully-INVERTED model
  (every related score below every unrelated: no directional switch,
  the no-switch median midpoint lands negative, clamps to 0.0, the
  fallback fires with p90 > 0) constructs it.
* RF-719 full form + RR35-16's rung-3 wiring: dispositioned (see the
  ledger entry) — three live Orchestrator entry points, all emitting
  via the threading form (grep-verified); the constructor move and
  the routing-key resurrection are registered, not churned.
"""

from __future__ import annotations

from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "capybase"


def test_r35fu1_the_run_path_honors_config_dir(
        tmp_path, monkeypatch, real_profile_loader):
    """R35FU-1 (fails pre-fix): the run path's resolve_provider call
    passed no config_dir — under --config DIR the provider JSON AND
    the profile resolved from ~/.config while calibrate wrote DIR.
    All three CLI seats thread args.config now (behavioral at the
    resolution seam + source-form at the seats)."""
    import json
    import capybase.provider_config as pc
    from capybase.config import Config

    d = tmp_path / "cfg"
    (d / "providers").mkdir(parents=True)
    (d / "providers" / "p1.json").write_text(json.dumps({
        "name": "p1", "base_url": "http://server-a.example:8086/v1",
        "model": "m1", "api_key": "k",
        "profile": "markdown"}))   # the required top-level field
    (d / "model_profile.markdown.json").write_text(json.dumps({
        "model": "m1", "prompt": {},
        "capability": {"max_tokens": 4096,
                       "generation_timeout_seconds": 60}}))

    # the resolution succeeds from the --config dir (the same file
    # the calibrate seat's resolver would write to)
    resolved = pc.resolve_provider(
        provider="p1", config_dir=d)
    assert resolved.profile_path.name == "model_profile.markdown.json"
    # source-form: all the CLI seats thread args.config (the run
    # path, provider show, the profile preview, and the check chain —
    # the check seat threads a PARAM: its first draft read `args`
    # from a scope that has none and the NameError fell into the
    # never-blocks blanket, caught by RR33-02's pin at the gate)
    src = (SRC / "cli.py").read_text(encoding="utf-8")
    assert src.count("config_dir=getattr(args, \"config\", None)") >= 3
    assert "config_dir=config_dir)   # the run path's" in src or \
        "config_dir=config_dir)" in src


def test_r35fu2_the_positive_overlap_fallback_persists():
    """R35FU-2: the overlap fallback's POSITIVE case — ok=True with
    a positive conservative floor — never had a pin (the four
    carried pins cover only the degenerate all-zero refusal). A
    fully-inverted model constructs it: no directional u->r switch,
    the no-switch median midpoint lands NEGATIVE, clamps to 0.0,
    the fallback fires with unrelated_p90 > 0."""
    import capybase.embeddings_calibration as ec
    from capybase.embeddings_corpus import SimilarityProbe

    class _InvertedClient:
        """query -> [1,0]; the model is INVERTED — its 'related'
        texts embed anti-correlated, unrelated positively."""

        def embed(self, texts):
            if isinstance(texts, str):
                texts = [texts]
            out = []
            for t in texts:
                if t.startswith("R:"):
                    out.append([-1.0, 0.0])
                elif t.startswith("U:"):
                    out.append([0.6, 0.8])
                else:
                    out.append([1.0, 0.0])
            return out

    probes = [SimilarityProbe(
        label=f"inv{i}", language="python", query=f"Q{i}",
        related=f"R:{i}", unrelated=f"U:{i}") for i in range(6)]
    real = ec.probes
    ec.probes = lambda: probes
    try:
        cal = ec.calibrate_thresholds(
            _InvertedClient(), embeddings_model="m")
    finally:
        ec.probes = real
    assert cal.ok is True                    # the endpoint is fine
    assert cal.min_similarity == cal.unrelated_p90   # the fallback's
    # positive reference — NOT the 0.0 permissive floor, NOT the
    # refusal's default
    assert cal.min_similarity > 0.0
    assert any("overlap" in n for n in cal.notes)
    assert not any("degenerate" in n for n in cal.notes)
    # the isotonic fit correctly drops (an inverted model has no
    # monotone separation)
    assert not cal.has_isotonic_fit
