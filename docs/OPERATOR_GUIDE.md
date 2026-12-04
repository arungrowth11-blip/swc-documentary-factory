# SWC Factory operator guide

This guide covers the v3.3 local workflow. It does not configure a scheduler,
call APIs as a health check, upload videos, or certify a production render.

## Before a run

1. Open `factory/config.yaml` or `factory/config_video2.yaml` and confirm the
   topic, topic slug, paths, voice, thresholds, and output settings.
2. Confirm the selected Python environment is `C:\SWC\venv`. Pipeline scripts
   import `python-dotenv`; the separate `venv_tts` environment does not
   currently include it.
3. Run the local diagnostics and a dry run:

   ```powershell
   .\venv\Scripts\python.exe factory\v13.py factory\config.yaml --diagnose
   .\venv\Scripts\python.exe factory\v13.py factory\config.yaml --dry-run
   ```

   Diagnostics inspect configured paths, free disk, installed modules, and
   local tools. They make no network requests. A dry run checks the current
   package if one exists; it does not generate artifacts.
4. Verify that required credentials are available in the configured `.env`
   file. Never put credentials in a topic queue, config committed to source,
   or metrics file.

## Run or resume the pipeline

Run the full configured pipeline:

```powershell
.\venv\Scripts\python.exe factory\v13.py factory\config.yaml
```

Resume from a stage or run a single stage with `--from` or `--stage`:

```powershell
.\venv\Scripts\python.exe factory\v13.py factory\config.yaml --from 5
.\venv\Scripts\python.exe factory\v13.py factory\config.yaml --stage 5
```

The default behavior validates stage markers and reuses unchanged valid
outputs. Use `--force` to rerun the selected stages. A stage failure blocks
later stages; inspect the per-run log under `factory/logs` before retrying.

## Quick mode

`--quick` disables only the optional video color-consistency sampling check.
All remaining enabled compliance checks and the final release gate stay active:

```powershell
.\venv\Scripts\python.exe factory\v13.py factory\config.yaml --quick
```

Use this for a faster iteration, not as a release bypass. The run log records
which optional check was skipped.

## Approved topic queue

`factory/topics_queue.yaml` starts empty by design. Add only topics approved by
the operator and supported by sourceable evidence:

```yaml
next_index: 0
topics:
  - topic: "An approved, researchable topic"
    slug: "ApprovedTopic"
```

Then run one complete queued topic:

```powershell
.\venv\Scripts\python.exe factory\v13.py factory\config.yaml --from-queue
```

The queue cursor advances only after the full run succeeds. A failed or
interrupted run leaves the cursor in place. Queue entries do not supply or
fabricate research sources.

To schedule this command using Windows Task Scheduler, create a task with:

- **Program/script:** `C:\SWC\venv\Scripts\python.exe`
- **Arguments:** `C:\SWC\factory\v13.py C:\SWC\factory\config.yaml --from-queue`
- **Start in:** `C:\SWC`
- **Trigger:** an operator-selected schedule that allows enough time for a
  full run and any required API quota.

Task Scheduler setup is intentionally left to the operator; this project does
not create or modify scheduled tasks.

## Compliance and safe fallbacks

- `validation.check_*` flags control individual checks; keep release checks
  enabled for publication runs.
- The final report records pass/warn/fail rows and remediation details under
  the package folder. The configured minimum score blocks release below its
  threshold; the higher pass threshold indicates the target score.
- If the generator cannot build any source card from the truth ledger, it adds
  an explicitly unverified placeholder. The placeholder remains a source-card
  failure and blocks the pipeline. Replace it with sourced evidence; do not
  treat the placeholder as a citation.
- Automatic recovery is limited to malformed title/header cases and is
  recorded for revalidation. It does not invent claims, source details, or
  rendered silence.

## Metrics and troubleshooting

- Monthly stage metrics and instrumented API-call counts are written under
  `paths.metrics_dir`.
- API counts are request counts for instrumented provider calls, generally on
  cache misses. They are not token totals, billing estimates, or a guarantee
  of provider quota reporting.
- `--diagnose` is local-only and does not test credentials or remote service
  availability. A skipped API reachability result is intentional.
- Keep at least the configured free-disk minimum. Low-memory mode limits media
  threads, frame caching, and parallel downloads; it does not relax compliance.
- For configuration failures, inspect the validation error and paths in the
  run log. For media-specific issues, retain the generated package and
  sidecars, fix the cause, then rerun the affected stage.

## Offline verification

From `C:\SWC`:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
.\venv\Scripts\python.exe factory\verify_factory.py
.\venv\Scripts\python.exe factory\v13.py --list-stages
```

Passing offline tests does not establish provider availability, legal
clearance, factual accuracy, upload readiness, or final audiovisual quality.
