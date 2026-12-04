# Factory troubleshooting

Start with the newest `run_*.log` in `factory/logs`. The stage name and final
captured subprocess output should identify the failing command.

1. **`No module named yaml`** — run the CLI with the project's activated Python
   environment (for example `.\venv_tts\Scripts\python.exe`).
2. **YAML parse error** — quote strings containing `:`, `#`, or special YAML
   characters; verify indentation with `--dry-run`.
3. **Required config key missing** — compare the YAML with
   `factory/config_video2.yaml`.
4. **Invalid topic slug** — use only letters, digits, `_`, and `-`.
5. **Working directory missing** — create `paths.working_dir` or correct it.
6. **Pipeline scripts directory missing** — correct `paths.scripts_dir`.
7. **Music/vault folder missing** — create the configured folder or correct
   `assets.music_dir` / `assets.vault_path`.
8. **Auto music set cannot be determined** — repair `factory/learnings.yaml`
   or set `music_set: a` or `music_set: b`.
9. **LLM credentials missing** — verify the provider key exists in
   `C:\SWC\config\.env`; do not put it in YAML.
10. **Package topic mismatch** — check `video.topic`, `video.topic_slug`, and
    the package's topic; a different topic is not reused.
11. **Package validation failed** — inspect the exact shot, word-count,
    source-card, CTA, title, SEO, thumbnail, and music errors.
12. **Graphics directory is empty** — inspect the graphics converter/renderer
    lines in the run log and ensure graphics dependencies are installed.
13. **Voice file missing** — check edge-tts connectivity and run
    `python scripts\02b_generate_english_voice.py` with the configured Python.
14. **API quota/rate limit** — the downloader retries transient HTTP errors;
    reduce repeated searches or wait for the provider quota to reset.
15. **Clip mapping remains incomplete** — check credentials/network and the
    reported missing shot IDs; do not assemble with a partial map.
16. **Subtitle validation failed** — regenerate SRTs and verify each cue has
    ordered timestamps and UTF-8 text.
17. **FFmpeg not found** — add the bundled `ffmpeg\bin` folder to `PATH` or
    invoke the project environment where FFmpeg is installed.
18. **FFmpeg output is partial** — inspect `.partial.mp4` and temp files, fix
    the logged error, then rerun stage 6.
19. **Final video duration differs from voice** — rerun stage 6 after checking
    the voice and shot durations; the runner requires a difference of at most
    five seconds.
20. **Director review blocks continuation** — open `director_review_full.json`,
    fix the listed compliance failures, and rerun stages 7 onward.
21. **Thumbnail output missing** — verify `thumbnail.text_overlay`, fonts, and
    the sampled frames in the `thumbnails` folder.
22. **Short starts beyond the video** — adjust short anchor positions or set a
    shorter `shorts.duration_seconds`; generated clips are clipped to video
    duration.
23. **Stage reruns unexpectedly** — inspect its marker; changed inputs,
    modified script/config, absent outputs, or validator failure invalidate it.
24. **Stage skips unexpectedly** — rerun that stage with `--force`; the
    validated marker will be regenerated.
25. **Upload is blocked** — fix the review report, title/description topic
    match, thumbnail/title match, or invalid subtitle cues before retrying.

22. **Low disk-space guard** — the runner stops before rendering when the
    working drive has less free space than `resource_guards.minimum_free_disk_gb`.
    Free space, then rerun the same command; do not delete package assets
    unless they are confirmed disposable.
23. **Circuit breaker open** — repeated failures from a stock-media API pause
    requests to that host. Wait through its cooldown and rerun the clip stage;
    check credentials and provider status before retrying. Other API clients do
    not yet use the shared breaker.
24. **Metrics write failure** — preserve the existing monthly JSON file,
    repair invalid JSON if needed, or set `paths.metrics_dir` to a writable
    location. Stage completion markers remain in the package directory.
25. **Local diagnostics** — run
    `.\venv_tts\Scripts\python.exe factory\v13.py factory\config_video2.yaml --diagnose`.
    Diagnostics do not test provider API reachability and do not reveal keys.

To resume from a failed stage, run
`python factory\v13.py factory\config_video2.yaml --from N`. To run just one
stage, use `--stage N`; its required prior artifacts must already exist.
