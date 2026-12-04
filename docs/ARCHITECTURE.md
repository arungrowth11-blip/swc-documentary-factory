# SWC Factory architecture

## Data flow

```text
YAML config + .env
        |
        v
v13 CLI -> config/path/resource validation -> correlated run log
        |
        +-> 1 Script/package -> 2 Graphics -> 3 Voice
        |                                |
        +-> 4 Clips + complete mapping -> 5 Subtitles
        |                                |
        +-> 6 FFmpeg assembly + duration validation
        |                                |
        +-> 7 Director review/compliance gate
        |                                |
        +-> 8 Thumbnail -> 9 Shorts + metadata
        |
        +-> explicit manual YouTube upload (13b_youtube_upload.py)
```

The configured working directory contains one timestamped folder per generated
package. A stage receives the topic, slug, configured paths, selected music set,
and UTF-8 Python environment through its process environment. The stage scripts
write their established artifacts into the package folder.

## Resume and outputs

Each successful stage writes `.stage_complete_<name>.json` into its package
folder. A marker contains the stage name, completion time, elapsed seconds,
input hash, and output paths/sizes. Small inputs are content-hashed; large media
inputs use size and modification time to avoid an expensive full-file read.
When a marker, input signature, output size, and stage validator all match, the
stage is skipped. `--force` ignores markers. Missing, empty, changed, or invalid
outputs cause the stage to rerun.

Existing package data is preserved on validation failure. The final video is
backed up before replacement, and only the newest configured number of backups
are retained. Failed FFmpeg renders use `.partial.mp4` names; old temporary
files are eligible for cleanup after the configured age.

## Failure paths

Configuration and prerequisite errors stop before the affected stage and
include a correction suggestion. Subprocess output is streamed into the run
log, timeouts terminate the child, and non-zero exits stop the pipeline.
Mapping, subtitle, video duration, director-review, thumbnail, and Shorts
outputs are checked before a completion marker is written. Director-review
compliance failures block subsequent stages and the uploader independently
checks the same report.

Run logs are written to `paths.logs_dir` as
`run_YYYYMMDD_HHMMSS_<topic-slug>.log`. Every entry carries the run ID; use
`--log-format json` for JSON Lines. Stage durations, outcome, and observed retry
lines are atomically recorded in `paths.metrics_dir/YYYY-MM.json`.
Credentials are read by provider scripts from the configured `.env` file; do
not put values in config files or print them in diagnostic output.

## Resource and API safeguards

`resource_guards.minimum_free_disk_gb` blocks pipeline execution when the
working drive is below the configured free-space threshold. Process memory is
warned when `psutil` is available; it is not a hard limit and does not inspect
child-process memory. The downloader and missing-clip repair scripts share
per-host circuit breakers and five-attempt exponential backoff with jitter.
Other external-service clients have not yet been migrated to this helper.

Run `python factory/v13.py --diagnose` for local config, path, disk, FFmpeg,
and credentials-file presence checks. This mode intentionally makes no network
requests and never prints credential values.

`scripts/20_srt_from_script.py` is retained as a compatibility entry point for
the maintained `20b_srt_english.py` generator.
