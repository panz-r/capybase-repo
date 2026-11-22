# SPEC-INDEX — the §-citation families (RR51-24's cure)

**The law (RR56-04's shape, extended):** the repo carries ~210 bare
`§N` citations across ~10 source families whose underlying documents
are **not in this tree**. A bare `§` never resolves on its own; it
resolves through THIS index: the family prefix (or the module's
dominant family below) names the source, and where a citation is
load-bearing for a law, **the mechanism named beside it governs** —
the citation is provenance, never authority. If a cited document is
ever tracked into the tree, re-anchor the load-bearing cites to it
and retire the corresponding row.

| Family prefix | Where it appears | Source (inferred from the citations' own contexts) |
|---|---|---|
| `design §N` | shadow_jury, jury_evidence, jury_pipeline, escalation, comment_reconciler | The Phase-4 jury + comment-reconciliation **design document** (SJ parts, §1 central safety property, §2 five-way verdict split, §5B/5C/5D phases, §6 juror composition, §7 chair fail-closed, §8 verdict schema, §9 invariants, §10 S gate, §12 rationale traceability, §13 reconciliation report, §14 juror prompts) |
| `ConGra §N` | classifier, sbcr, diff | The **ConGra** paper (arXiv:2605.16646 — named verbatim at `sbcr.py`'s §4.1; §3.3 operation signatures, §5.1 diff alignment) |
| `survey §N` / `Surveys §N` | orchestrator, correspondence, structural_resolver, context_builder, conflict_extractor, risk | The conflict-resolution **survey** (§1 entity-level foundation, §1.2 semistructured merge, §2.2 rename handler, §3.2 RefMerge composition, §4.1 SBCR, §4.2 Summer line-granular rules, §5.2 budget grounding, §5.3 Rover cross-file, §6.4 layer-1 structural, §6.7 routing/hybridization) |
| `feedback §N` | prompt_profile, repair_calibration, diagnostic_text, quality | The **feedback/calibration report** (§3.1 rule_emphasis / side_ordering, §3.2 retry_schedule, §5.1 failure_mode, §7.2 Pass@k / Pass^k) |
| `REPORT-N §M` / `REVIEW-REPORT §M` / `RF-NNN` | outcome_latch, atomic_io, import_union, file_linker, jury_evidence | The repo's **own numbered review reports** (REPORT-22 §4, REPORT-23 §4, REVIEW-REPORT §5.3, REV-REPORT-51 §3.05) — the only family whose sources are repo history |
| `semver §N` | structural_resolver | The **semver specification** (§10 precedence) |
| `ISO C++ §N` | structural_resolver | The **C++ standard** (§16.4 alternative tokens) |
| `§3.4's RF` / list-union axes | list_union | The list-merge **family design note** (line/entry axes) |
| `§4.3`, `§7.1` | stats | A **robust-statistics reference** (MAD/Hodges-Lehmann, trimmed KS) |
| bare `§N` in list_union/whole-file modules | list_union, import_union, file_linker | Same-family design notes — resolve by module per above |

## The re-anchor rule for load-bearing cites

When a `§` citation is the only name a law carries (no mechanism name
beside it), the fix is the RR56-04 shape: add the mechanism name at
the cite — `(§9 comment lineage)` becomes self-resolving — rather
than tracking the absent document. New code must not add bare `§`
citations without either a family prefix or a mechanism name.
