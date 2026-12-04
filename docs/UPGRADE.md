# Extending the Factory

## Add a stage

1. Add an ordered entry to `STAGES` in `factory/v13.py`.
2. Add a stage method that runs the script and returns its output paths.
3. Add a `validate_<stage>()` method that checks the output files and
   domain-specific invariants; never validate only the process exit code.
4. Add the stage's scripts, input artifacts, output paths, and validator to
   `stage_methods()`.
5. Add the feature toggle only if the stage is genuinely optional.
6. Add tests for valid output, missing/empty output, and resume invalidation.
7. Update the stage list, this architecture, README quickstart, and
   troubleshooting guide.

## Add an LLM provider

Keep credentials in `.env` and load them through `SWC_ENV_FILE`. Use explicit
connect/read timeouts, validate the response schema before consuming it, log
provider/model/status (never key material), and use bounded exponential backoff
for transient 429/5xx failures. Test malformed, empty, and unavailable-provider
responses. Prompt caching must be keyed by a content hash and invalidate when
model, prompt, or relevant config changes.

## Add a media source

Normalize its search result into the downloader's existing clip record shape,
validate response fields before scoring, and save downloads to a `.partial`
path. Promote only non-empty files after successful completion. Deduplicate
using the provider's stable source ID and update the index atomically. Add tests
for malformed responses, retries, empty downloads, and repeat runs.

## Configuration and compatibility

Add new defaults to both maintained config examples and `validate_config()`.
Prefer environment-provided paths over embedded `C:\SWC` paths. Keep the stage
CLI backward-compatible: old single-config invocation continues to run the full
pipeline, while optional stages remain guarded by `features`.

## Sovereign 16.0 compliance

Both maintained video configs enable the Phase 1 and Phase 2 `validation.check_*`
flags. `factory/validate.py` runs these package and settings checks before later
stages. Research claims are assigned source IDs; the generator injects source
cards from that ledger, and chart graphics must reference a ledger source ID,
provide units, and render the supplied numeric values rather than hardcoded
percentages. During assembly validation, FFmpeg also checks the planned climax
window for silence and measures the rendered loudness and true peak.

Run `python -m unittest discover -s tests -v` for the fixture-only compliance
and regression suites. These tests do not call external providers or render
media; they mock FFmpeg measurements.

Run focused checks from the repository root:

```powershell
.\venv_tts\Scripts\python.exe -m unittest discover -s tests -v
.\venv_tts\Scripts\python.exe factory\v13.py factory\config_video2.yaml --dry-run
```
# Factory reliability audit follow-up

Both maintained YAML files use `config_version: 3`. Configurations without a
version remain accepted as legacy version 2. Version 3 adds optional
`paths.metrics_dir` and `resource_guards` values; missing values receive
backward-compatible defaults in the orchestrator.

The additional runtime and verification code is in
[`resilience.py`](../factory/resilience.py),
[`verify_factory.py`](../factory/verify_factory.py), and the updated
[`v13.py`](../factory/v13.py). The 20_srt_from_script.py entry point forwards
to the maintained subtitle generator.

## Migration

From the repository root in PowerShell:

```powershell
.\venv_tts\Scripts\python.exe -m unittest discover -s tests -v
.\venv_tts\Scripts\python.exe factory\verify_factory.py
.\venv_tts\Scripts\python.exe factory\v13.py factory\config_video2.yaml --diagnose
.\venv_tts\Scripts\python.exe factory\v13.py factory\config_video2.yaml --dry-run
```

The dry run can correctly exit nonzero when the selected existing package does
not meet content gates. Do not start a full render merely to test a config.
The local-only audit intentionally does not configure external AI-video
providers, publishing, analytics, comment access, or webhook credentials.

## Verification boundary

`verify_factory.py` runs unit tests, parses maintained configs, compiles the
pipeline files it names, and checks the workspace drive's free space. It does
not make external API requests, certify provider credentials, or establish
end-to-end media quality. The shared retry/circuit-breaker helper is currently
wired only into the stock downloader and missing-clip repair clients.
