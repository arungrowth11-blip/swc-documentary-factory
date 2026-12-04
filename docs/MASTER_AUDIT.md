# SWC Factory master audit

**Audit date:** 2026-10-20  
**Scope:** Repository state and checks available locally; no external API calls,
upload, or production render was run. The supplied Sovereign brief describes
many rules only by title, so a status of incomplete means the present code does
not demonstrate enforceable, tested compliance with the supplied requirement.

## 1. Executive summary

The factory has a nine-stage runner, configuration/content checks, resume
markers, cached provider/search responses, output validation, and a
director-review upload gate. This follow-up adds correlated logs, monthly stage
metrics, streaming hash calculation, a free-disk guard, local diagnostics, a
shared retry/circuit-breaker helper in the two stock-media request clients, an
offline verification script, and a compatibility implementation for the
previously empty `20_srt_from_script.py`.

This is **not production-certified**. The current rule-level remediation
estimate is **22 of 66 rules with real enforced checks (~33%)**, plus **12
advisory** and **32 missing or unverified**. This is an estimate, not a per-run
compliance score or code-coverage measure; the generated final report depends
on enabled checks and available evidence. Phase 4's matrix contains **35
unique section rows**: its stated target of exactly 30 conflicts with retaining
all mapped sections and adding the six requested Stage-1 checks. The
implementation keeps the checks rather than dropping them to force a count.
The brief says "14 rules" and targets 35/66, but enumerates P22-P34 and 13
validators; this implementation covers those 13 enumerated validators and
does not invent a fourteenth rule. No external AI-video provider, analytics,
scheduler, multi-provider publishing, or notification integration is claimed.
Production rendering and end-to-end verification of media-specific gates
remain outstanding.

## 2. Sovereign compliance matrix

Legend: `✓ Complete` = enforcement and targeted test; `⚠ Test missing` =
enforced in code but lacks a targeted test; `✗ Incomplete` = partial or
insufficient enforcement; `❌ Missing` = no demonstrated implementation.

| Sovereign Rule | Status | Evidence | Fix / remaining work |
|---|---|---|---|
| §0 System identity | ❌ Missing | No machine-enforced identity rule in pipeline | Define a testable editorial/system identity contract |
| §1 Mission | ❌ Missing | No mission gate in configuration or package validation | Add explicit required mission metadata and tests |
| §2 Environment | ✗ Incomplete | Config paths and UTF-8 subprocess environment exist; no complete environment matrix | Move path defaults out of code and validate all platform prerequisites |
| §3 Fallback hierarchy | ✗ Incomplete | Some content providers have fallback; shared resilience helper only covers stock HTTP clients | Centralize provider order, breaker and fallback policy and test each provider |
| §4 Editorial persona | ✓ Complete | Phase 4 voice configuration validator and startup gate; fixture tests | Audio identity and pronunciation quality still need human listening |
| §5 Truth rule | ✓ Complete | Phase 2 truth-rule validator, package gate, and fixture tests | Human review is still needed for nuanced claims |
| §6 Pre-production intelligence | ✓ Complete | Topic/audience/question/contradiction/revelation schema gate and tests | Research truth itself still requires source review |
| §7 Research tiers | ✓ Complete | Tiered ledger validator and fixture tests | Does not independently authenticate sources |
| §8 Truth ledger | ✓ Complete | Claim/source/date/confidence/type schema validator and fixture tests | Does not independently authenticate sources |
| §9 Current information | ❌ Missing | No currentness/date verification gate | Add source dates and a configurable freshness policy |
| §10 Financial accuracy | ✓ Complete (scoped) | Phase 4 detects configured revenue/profit confusion patterns with fixtures | Not a general audit of every financial assertion or investment advice |
| §11 Political/legal control | ✓ Complete (scoped) | Phase 4 flags unattributed absolute criminal/legal allegations; fixtures cover pass/fail | Not a comprehensive defamation or political-bias review |
| §12 Three-act structure | ✓ Complete | Named act ordering validator and fixture tests | Editorial quality within acts remains subjective |
| §13 Retention architecture | ✓ Complete (scoped) | Open-loop count and maximum-gap validator with tests | Question marks are a proxy, not a semantic retention review |
| §14 Information density | ✓ Complete | Timed information-beat coverage validator and fixtures | Density threshold is configurable and should be calibrated by editors |
| §15 Visual storytelling | ✓ Complete (scoped) | Shot-size coverage validator and fixtures | Does not judge shot relevance |
| §16 Visual metaphor engine | ✓ Complete (scoped) | Visual-metaphor coverage validator and fixtures | Metaphor quality remains subjective |
| §17 Visual contrast | ✓ Complete | Worker/wealthy contrast validator and targeted fixtures | Keyword coverage is not an editorial fairness review |
| §18 Character continuity | ❌ Missing | No character bible or continuity metadata | Defer until a selected AI provider and asset workflow are defined |
| §19 Location continuity | ❌ Missing | No location-lock metadata or checker | Add sequence location IDs and continuity validation |
| §20 AI generation formula | ❌ Missing | No complete subject/environment/action/camera/lens/light validator | Add prompt schema and tests when AI generation is selected |
| §21 AI negative prompt | ❌ Missing | No required negative-prompt field enforced | Add required negative prompt field to AI-shot schema |
| §22 AI failure recovery | ❌ Missing | No classified visual-failure recovery workflow | Define provider-neutral failure classes and safe retry policy |
| §23 First/last frame continuity | ❌ Missing | No frame matching metadata or check | Add frame references and editorial approval gate |
| §24 Shot redundancy | ❌ Missing | Mapping requires shot coverage, not backup assets | Add optional primary/backup mapping and failover tests |
| §25 No-repeat visual | ❌ Missing | No duplicate-object/visual-reuse validation | Add asset-level duplicate detection and editor review |
| §26 Real-footage rule | ✗ Incomplete | Stock and generated sources are represented, but source suitability is not enforced | Validate real-event vs metaphor source categories |
| §27 Music system | ✓ Complete (scoped) | Four-act cue requirements retained; local music sets selected by config | Listening review remains necessary |
| §28 Sound design | ✓ Complete (scoped) | FFmpeg-generated whoosh/riser/impact cues, audit sidecar, and sampled audio-energy check | Audio-energy analysis does not classify SFX timbre; listen to final mix |
| §29 Climax silence | ✓ Complete | Shot-scaled mute and rendered-window audio check, including fixture tests | Confirm silence placement on a real final render |
| §30 TTS voice | ✓ Complete (config-level) | Mature male voice-profile validator and startup gate with fixtures | Does not measure synthesized voice timbre |
| §31 Pronunciation dictionary | ✓ Complete (metadata-level) | Required ProPublica/IRS/Zuckerberg overrides checked against narration; fixture tests | TTS provider must consume the overrides for spoken output to change |
| §32 Zero-edit TTS numbers | ❌ Missing | No checker for spoken-number-safe text | Add numeric normalizer and narration regression tests |
| §33 Script length | ✓ Complete | `validate_script()` checks configured bounds; `test_script_rules` exercises it | Keep bounds configurable and add explicit lower/upper boundary cases |
| §34 Exact TTS format | ✗ Incomplete | Script generation exists; required copy blocks/timeline actions are not schema-validated | Define and validate the precise output format |
| §35 Automated phases | ✓ Complete | Nine registered stages, stage markers and stage tests | Keep stage map, output validators and resume tests in sync |
| §36 Phase details | ✗ Incomplete | Stage implementation covers production flow but not each rule detail | Map each phase requirement to explicit validators/tests |
| §37 Phase details | ✗ Incomplete | Same | Same |
| §38 Phase details | ✗ Incomplete | Same | Same |
| §39 Phase details | ✗ Incomplete | Same | Same |
| §40 Folder structure | ✓ Complete | Required package files/folders checked at assembly, including Hindi subtitles when enabled | Legacy packages need the expected folders before assembly |
| §41 CapCut track structure | ❌ Missing | No CapCut project/timeline export validation | Add only if CapCut project output is a supported deliverable |
| §42 Audio mix | ✓ Complete (configured mix-level) | Music gain target is validated and applied in assembly; tests cover range/target | Final mix-level check is not a separate stem-isolation measurement |
| §43 Audio mastering | ✓ Complete | Integrated loudness and true peak measured on the rendered video with fixture tests | Validate against real program material before release |
| §44 Brand typography | ✓ Complete (config/image-level) | Font allowlist, optional PIL font metadata inspection, thumbnail readability tests | Flattened images cannot reveal which font was rendered without a sidecar |
| §45 Subtitles | ✓ Complete | SRT order/overlap plus word count, line count and duration style checks | Subtitle-to-speech synchronization remains unmeasured |
| §46 Motion design | ✓ Complete (metadata/render-setting-level) | Graphic motion metadata gate and renderer zoom capped at 105%, fixture tests | Camera movement on stock footage is not independently inferred |
| §47 Color grade | ✓ Complete (settings-level) | Color-grade values validated and applied by final assembly; Phase 1 fixtures | No rendered-frame colorimetry test |
| §48 Graphic language | ✓ Complete (palette-level) | Declared black/gold/white palette and neon RGB/color rejection tests | Pixel-level scans of every rendered frame are not performed |
| §49 Data visualization | ❌ Missing | No chart-specific schema or accuracy validation | Add sourced-data chart schema and review gate |
| §50 Source cards | ✓ Complete (ledger-link-level) | Source cards auto-injected from ledger and their IDs/fields validated; renderer and fixtures | Human must still verify the cited source substantiates its claim |
| §51 Copyright control | ✓ Complete (source-allowlist-level) | Approved stock/generated source identifiers and prohibited YouTube URLs checked with fixtures | Individual asset license terms are not downloaded or independently verified |
| §52 Thumbnail system | ✓ Complete | Generator writes v1, person-focus v2, and symbol-focus v3; all required outputs are checked | Visual suitability still needs operator review |
| §53 Promise match | ✓ Complete (keyword-level) | Thumbnail/title meaningful-keyword match validator and fixtures | Semantic promise alignment remains a human review task |
| §54 SEO | ✓ Complete (package-level) | Tags, hashtags, ordered chapter timestamps and package metadata checked | Search performance and upload-platform acceptance are not tested |
| §55 CTA system | ✗ Incomplete | CTA phrases and CTA shots are checked; placement/subtlety is not | Validate placement and require human review for tone |
| §56 Final QC gate | ✓ Complete (score-gate-level) | Final categorized pass/warn/fail matrix is written before upload handoff; 80% target and 60% floor tested | Matrix only measures implemented checks; it is not a substitute for human review |
| §57 Final export | ✗ Incomplete | Current filename is `SWC_FINAL_video.mp4`, not requested topic/year convention | Make export naming configurable and update upload references |
| §58 Short-form extraction | ✗ Incomplete | Configured count and output checks exist; best-moment scoring and duration probing need gates | Probe durations and validate selection rationale |
| §59 Post-publication learning | ✗ Incomplete | Learning utilities exist; no verified scheduled feedback loop | Integrate only with explicit API scope and consent |
| §60 Version control | ✗ Incomplete | Resume markers and final-video backups exist; all stage outputs are not versioned | Add per-stage retained versions and rollback policy |
| §61 Revision rules | ❌ Missing | No revision-policy enforcement | Define revision states and protect approved outputs |
| §62 Three new topics | ❌ Missing | No topic suggestion pipeline | Add optional reviewed topic suggestions |
| §63 Absolute production rules | ✗ Incomplete | Some checks exist; broad rules are not executable/testable | Decompose each rule into measurable criteria |
| §64 Cinematic standard | ✗ Incomplete | Director review exists but subjective standard has no calibrated rubric | Version a rubric and retain human sign-off |
| §65 Activation | ✗ Incomplete | CLI and stages activate the factory; no complete Sovereign activation contract | Define prerequisites, acceptance and release procedure |

## 3. Critical bugs and fixes

1. **Empty subtitle entry point — fixed.** `scripts/20_srt_from_script.py:1-8`
   was zero bytes, so invoking the legacy name silently did nothing. It now
   forwards to `20b_srt_english.py`; compile verification covers both. The
   complete compatibility implementation is:

   ```python
   import runpy
   from pathlib import Path

   if __name__ == "__main__":
       runpy.run_path(str(Path(__file__).with_name("20b_srt_english.py")), run_name="__main__")
   ```

2. **No run correlation or persistent stage metrics — fixed for orchestrated
   stages.** Run ID creation is at `factory/v13.py:140`, stage metrics at
   `factory/v13.py:508`, and retry-message capture at `factory/v13.py:447`.
   Retry counts reflect messages emitted by child scripts; this is not complete
   instrumentation of every API request.
3. **Large-file hashing used whole-file reads in the orchestrator — fixed.**
   `factory/v13.py:78` now hashes in 8 KiB chunks; large media retains the
   size/mtime signature optimization.
4. **Missing disk/resource preflight and operator diagnosis — fixed in part.**
   `factory/v13.py:550` blocks low-disk runs and `factory/v13.py:577` checks
   local prerequisites. The optional process-memory warning only works when
   `psutil` is installed and does not inspect child render processes.
5. **Downloader retries lacked jitter and a circuit breaker — fixed for two
   stock-media HTTP clients.** `factory/resilience.py:12` and
   `factory/resilience.py:66` implement breaker/retry logic, wired from
   `scripts/05b_multi_source_downloader.py:111` and
   `scripts/05e_fix_missing_14.py:69`. Other provider clients are not migrated.
6. **`--force` and stale-temp cleanup had edge cases — corrected in the prior
   implementation.** Force now regenerates a valid existing package; stale
   temporary directories are processed deepest-first.

No known issue in this list is represented as fixed beyond the specific scope
stated. The existing package quality failures and missing uploader dependency
remain environmental/content blockers, not regressions concealed by the audit.

## 4. Missing Sovereign rules

Use the missing/incomplete rows above as implementation order: add a
versioned package schema for claims, sources, and source cards; require
source-date and legal/financial review; then add visual/audio metrics and
continuity metadata. Rule-level tests should be added with each validator,
not inferred from a broad integration test.

The largest structural gap is that the brief describes editorial outcomes but
does not supply the full text of the Sovereign 16.0 rules or the definitions
for §§0–3 and §§36–39. The matrix is therefore intentionally conservative; it
does not invent criteria that were not supplied.

## 5. Enterprise reliability additions

| Requirement | Status | Notes |
|---|---|---|
| Circuit breaker | Partial implementation | Per-host for the downloader and repair client only; five consecutive failed logical calls open it, then one half-open probe |
| Exponential backoff + jitter | Implemented in those two clients | Five attempts; delay is `base * 2^attempt + U(0,1)`, capped at 60 seconds |
| Idempotency | Partial | LLM/search cache and stage markers exist; not every API operation is idempotent |
| Streaming I/O | Improved | SHA-256 uses 8 KiB chunks; other media/file operations require separate audit |
| Atomic writes | Partial | Stage markers, metrics, cache, and selected artifacts use temp-and-replace |
| Correlation IDs | Implemented for orchestrator logs | Child output is wrapped in a parent stage log carrying the run ID |
| Metrics | Implemented for orchestrated stages | Monthly JSON includes duration, success/failure, retry-message count; no historical dashboard |
| Graceful degradation | Partial | Existing provider fallback and clip fallback are retained; missing sources are not silently fabricated |
| Resource guards | Partial | Configurable free-disk stop; optional current-process memory warning; no child-process enforcement |
| Auto-diagnostics | Partial | Local `--diagnose`; automatic diagnostics on every failure and external API probes are not enabled |

## 6. Advanced features

The following are **not implemented** in this local-only pass: Kling/Hailuo/Pika
API integration, character/location continuity bible, YouTube A/B thumbnail
experiments, scheduled publishing, Spanish/Portuguese output, YouTube Analytics
feedback, trend monitoring, hook experiments, comment classification,
asset-level backup shots, per-stage version archives, notifications, and a web
dashboard. These require provider/API choices, OAuth scopes or credentials,
and/or explicit cost and operational decisions. The `--diagnose` CLI is a
local-only self-check; it does not verify network/API reachability.

## 7. New and upgraded files

New:

- [`factory/resilience.py`](../factory/resilience.py) — circuit breaker and bounded retry helper.
- [`factory/verify_factory.py`](../factory/verify_factory.py) — offline self-verification.
- [`factory/utilities.py`](../factory/utilities.py) — local topic/queue, recovery, usage metrics, resource, and diagnostics helpers.
- [`factory/topics_queue.yaml`](../factory/topics_queue.yaml) — empty template for operator-approved topics.
- [`tests/test_resilience.py`](../tests/test_resilience.py) — breaker/backoff behavior tests.
- [`tests/test_compliance_deep.py`](../tests/test_compliance_deep.py) and [`tests/test_utilities.py`](../tests/test_utilities.py) — fixture-only deep compliance and utility tests.

Upgraded:

- [`factory/v13.py`](../factory/v13.py) — run IDs, stage metrics, streaming hashes, resource guard, queue/quick mode, stage compliance checks, and `--diagnose`.
- [`factory/factory_logging.py`](../factory/factory_logging.py) — run ID in text and JSON logs.
- [`factory/validate.py`](../factory/validate.py) and both maintained configs — v3.3 validation flags, deep media/content checks, and final compliance reporting.
- [`scripts/05b_multi_source_downloader.py`](../scripts/05b_multi_source_downloader.py) and [`scripts/05e_fix_missing_14.py`](../scripts/05e_fix_missing_14.py) — shared resilient HTTP requests and Pexels request counters.
- [`scripts/01_generate_script.py`](../scripts/01_generate_script.py), [`scripts/01e_convert_ai_to_graphics.py`](../scripts/01e_convert_ai_to_graphics.py), [`scripts/14_director_review.py`](../scripts/14_director_review.py), and [`scripts/21b_srt_hindi.py`](../scripts/21b_srt_hindi.py) — cached provider-call accounting.
- [`scripts/10b_v6_final.py`](../scripts/10b_v6_final.py), [`scripts/08b_generate_graphics_universal.py`](../scripts/08b_generate_graphics_universal.py), and [`scripts/20b_srt_english.py`](../scripts/20b_srt_english.py) — climax audio, graphic metadata, and subtitle timing improvements.
- [`scripts/20_srt_from_script.py`](../scripts/20_srt_from_script.py) — legacy command compatibility.
- [`docs/ARCHITECTURE.md`](ARCHITECTURE.md), [`docs/TROUBLESHOOTING.md`](TROUBLESHOOTING.md), and [`docs/UPGRADE.md`](UPGRADE.md) — operator documentation.
- [`docs/OPERATOR_GUIDE.md`](OPERATOR_GUIDE.md) — v3.3 run, queue, quick-mode, metrics, and Task Scheduler instructions.
- Tests under [`tests/`](../tests/) cover the added reliability behavior.

## 8. Config v3.3

Both maintained configs are now version 3.3. They retain the existing pipeline
settings and include:

```yaml
config_version: 3.3

paths:
  metrics_dir: "C:/SWC/factory/metrics"
  topic_queue: "C:/SWC/factory/topics_queue.yaml"

resource_guards:
  minimum_free_disk_gb: 5
  warn_process_memory_gb: 2
```

The configs also enable the deep validation flags, local API-call counters,
low-memory limits, queue support, and final compliance thresholds. Legacy
configurations remain accepted with defaults for the added optional settings.
This does not imply that every speculative advanced feature is implemented.

## 9. Migration

No data migration is required. Back up the two YAML files before editing.
Existing configs without `config_version` remain supported. To adopt v3,
copy the three YAML fragments above into each maintained config, adjust paths
for the installation, and run the verification commands in section 12.

## 10. Test expansion

The test suite now covers circuit state transitions, half-open probes,
retry exhaustion, jitter/backoff cap, local diagnostics, disk guard, stale
temporary cleanup, monthly stage metrics, run-ID logging, deep compliance,
utility behavior, config resource validation, and existing
validation/cache/encoding behaviors. Run from the project virtual environment:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```

## 11. Documentation

Operator and maintainer updates are in
[`ARCHITECTURE.md`](ARCHITECTURE.md),
[`TROUBLESHOOTING.md`](TROUBLESHOOTING.md),
[`UPGRADE.md`](UPGRADE.md), [`OPERATOR_GUIDE.md`](OPERATOR_GUIDE.md), and this audit report.

## 12. Final verification

From `C:\SWC` in PowerShell, using the project environment (which includes
`python-dotenv`, required by the pipeline scripts):

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
.\venv\Scripts\python.exe factory\verify_factory.py
.\venv\Scripts\python.exe factory\v13.py --list-stages
.\venv\Scripts\python.exe factory\v13.py factory\config.yaml --diagnose
.\venv\Scripts\python.exe factory\v13.py factory\config_video2.yaml --diagnose
.\venv\Scripts\python.exe factory\v13.py factory\config.yaml --dry-run
.\venv\Scripts\python.exe factory\v13.py factory\config_video2.yaml --dry-run
```

The two dry runs may fail because the currently selected packages lack required
content fields/cards. A successful offline verification is not proof of live
provider API access, upload readiness, or rendered media quality.

The Phase 4 local verification completed **200 unittest cases** successfully;
the modified Python modules also passed `py_compile`. This does not certify a
production render or change the rule-level readiness estimate above.

## 13. Phase 3A/4 status

The v3.3 follow-up adds 15 local deep validators and a categorized compliance
report, plus topic preparation, explicitly unverified source placeholders,
runtime estimates, API-call counters, bounded title recovery, an opt-in topic
queue, low-memory settings, and local-only diagnostics. Phase 3A adds rendered
audio/color checks, graphics-file evidence, and mapped-source checks. Phase 4
deduplicates the final matrix by section while composing related deep checks
under canonical entries, wires capability flags to their consumers, removes
thumbnail-directory creation from Stage 6, and derives rendered SFX cue timing
from shotlist boundaries or explicit timestamp overrides. These validators
strengthen checks for existing Sovereign rules; they do not add new Sovereign
rule IDs to the 66-rule audit. The 35 matrix rows are unique sections, not 35
new Sovereign rules.

API counters record instrumented provider requests on cache misses and store
monthly JSON in `paths.metrics_dir`. They count requests, not tokens, charges,
or actual quota usage. The queue template is intentionally empty: only add
operator-approved, fact-checkable topics. `--from-queue` advances its cursor
after a complete successful run; it is not a scheduler.

`--quick` skips only the optional rendered color-consistency sampling check.
It does not disable the other configured release checks or the final
compliance gate. Safe fallbacks are logged and remain release-blocking where
evidence or rendered output is required. No external API calls, uploads, or
production renders were used for this offline verification.

The project environment at `venv` includes `python-dotenv`; the separate
`venv_tts` currently does not. Do not run the full pipeline with `venv_tts`
until that already-used script dependency is available there.
