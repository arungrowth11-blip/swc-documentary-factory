# Compliance Reality: Phases 3A and 4

Phase 3A replaces configuration- and metadata-only evidence with rendered-media
checks for audio loudness, sampled-frame color, graphics output files, and
mapped clip sources. This deliberately makes the score less optimistic when
the rendered deliverables do not satisfy the checks.

## Score impact

The Phase 3A remediation estimate is a change from approximately **26/66
claimed checks to 22/66 honestly passing checks** (about 33%). These are
estimates from the remediation brief, not a hard-coded score or a guarantee:
the generated `compliance_final.json` is the source of truth for each run.
The score is calculated from the rules enabled in that run's configuration.

Previously published videos are not changed. Re-running the new checks against
older renders may now report failures; those reports do not alter or retract
published content.

## What is measured now

| Rule | Real evidence | Important limitation |
| --- | --- | --- |
| §42 Audio mix | FFmpeg `ebur128` integrated loudness on the final MP4; default target is -17 LUFS ±3 dB. | Measures the final combined audio stream, not the separate voice/music stems. |
| §47 Color grade | Five extracted frames checked for mean brightness, pixel standard deviation, and a warm red-over-blue bias. | A heuristic, not a color-science or shot-by-shot creative-quality assessment. |
| §48 Graphics | Graphic shot metadata and the presence of a corresponding `.mp4`, `.png`, `.jpg`, or `.jpeg` under `graphics_output`. | File presence does not prove the graphic's content is correct or legible. |
| §51 Copyright | Each `clips_mapping.json` path is checked against blocked-source terms and known safe-path hints. | A path hint is not proof of a license; operators must retain and verify source licenses. |

The previous assembly/config, package metadata, and source-field checks remain
available as `*_advisory` validators. They are logged separately and do not
replace the real final compliance result.

## Configuration and migration

The maintained `factory/config.yaml` enables all eight Phase 3A flags by
default. For other per-video configuration files, merge the following keys
under `validation` before the next run:

```yaml
check_audio_mix_real: true
check_audio_mix_advisory: true
check_color_grade_real: true
check_color_grade_advisory: true
check_graphics_files_real: true
check_graphics_language_advisory: true
check_copyright_real: true
check_copyright_advisory: true
audio_mix_target_lufs: -17
```

PowerShell migration and verification:

```powershell
Copy-Item .\factory\config.yaml .\factory\config.yaml.pre-phase3a
Get-Content .\factory\config.yaml | Select-String 'check_(audio_mix|color_grade|graphics_files|graphics_language|copyright)_(real|advisory)'
python -m unittest tests.test_real_media_checks
python -m py_compile factory\validate.py factory\v13.py tests\test_real_media_checks.py
```

Before applying the gate to an existing project, confirm that the render,
`graphics_output` files, and `clips_mapping.json` are present. Do not re-run
published videos solely to update their compliance score.

## Phase 4 cleanup and operational behavior

The final compliance matrix contains one row for each of **35 unique section
IDs**. Related deep validators are composed under canonical section rows
rather than emitted as duplicate sections. The Phase 4 brief's exact 30-row
target conflicts with its listed existing sections plus six requested
Stage-1 checks; this implementation retains all mapped checks instead of
dropping five rows to meet that count. The additional Stage-1 checks include
pre-production research, spelled-number safety, script word count, CTA,
data-visualization integrity, and YouTube SEO.

Other behavior changes:

- The configured capability flags now gate the corresponding fallback,
  recovery, and usage-tracking behavior. API metrics count instrumented
  non-cached calls; they are request counts, not charges or tokens.
- Automatic recovery is limited to malformed titles in the Stage-1 package.
  The package is revalidated after repair; unsuccessful recovery restores the
  original package and leaves the original stage error authoritative.
- Stage 6 no longer creates a `thumbnails` directory as a shortcut. Stage 8
  still requires at least one non-empty `thumbnail_*.jpg`.
- Sound-effect transition placements are resolved from package shotlist
  section durations. Explicit `assembly.sfx_timestamps` values are supported
  as intentional overrides; fixed transition timestamps are no longer
  maintained as config defaults.

The matrix currently contains **35 unique sections**, not 35 new Sovereign
rules. The rule-level status estimate is 22 rules with real enforced checks,
12 advisory checks, and 32 missing or unverified; it is not a per-run score.

## Verification checklist

- [ ] FFmpeg and ffprobe are available on `PATH`.
- [ ] Pillow and numpy are available for the sampled-frame color check.
- [ ] `SWC_FINAL_video.mp4` has an audio stream whose integrated loudness is
  within the configured target and tolerance.
- [ ] Each non-text graphic shot has a rendered file in `graphics_output`.
- [ ] `clips_mapping.json` exists and contains paths that can be traced to
  license-safe sources.
- [ ] `compliance_final.json` and `compliance_summary.md` contain the
  authoritative final-check results; the run log records advisory results
  separately with the run ID.
- [ ] Existing regression tests still pass.
