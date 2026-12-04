# SWC GitHub Actions + Kaggle GPU

The `SWC Factory` workflow supports two modes:

- `full_github` runs the configured Factory stages on an Ubuntu GitHub-hosted
  runner. FFmpeg uses NVENC when available and otherwise falls back to CPU.
- `hybrid_kaggle` runs Stages 1-5 on GitHub Actions, sends a secret-free input
  archive to a private, per-run Kaggle dataset, and runs Stages 6-8 in a private
  Kaggle GPU kernel. GitHub Actions downloads the render and Director report,
  checks the shared upload gate, then optionally runs Shorts (Stage 9) and the
  private YouTube upload (Stage 10).

## Repository and account setup

1. Add GitHub Actions secrets for the provider keys used by the selected profile:
   `GEMINI_API_KEY`, `GROQ_API_KEY`, `PEXELS_API_KEY`, `PIXABAY_API_KEY`,
   `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN`,
   `KAGGLE_USERNAME`, and `KAGGLE_KEY`.
2. In Kaggle account settings, add a Kaggle Secret named `GEMINI_API_KEY`.
   Director Review reads that secret inside the private kernel. The GitHub
   workflow never adds API credentials to the Kaggle input dataset.
3. If music assets are not present in the repository, create a private Kaggle
   asset dataset with at least one `set_a`-`set_d` directory, each containing
   `music_act1.mp3`, `music_act2.mp3`, and `music_act3.mp3`. Enter its
   `owner/dataset-slug` as the workflow's optional `asset_dataset` input.
4. Configure the profile YAML and ensure provider API credentials and media
   sources are available to the workflow. The `config/.env` file and local
   OAuth files are never packaged or uploaded.

The workflow forces YouTube privacy to `private`, regardless of profile
settings. Uploads are opt-in per dispatch (the dispatch default is enabled) and
Stage 10 runs only after the Director report passes the configured score,
compliance, and `PUBLISH_NOW` checks. Disable `upload_youtube` on dispatch to
render and review without uploading.

## Artifact handoff

The Kaggle input archive contains the selected package, required Python source,
VisualKit source, configured music/assets, and mapped clips. It excludes `.env`,
OAuth credentials, pickle tokens, caches, logs, and partial renders. Kaggle
outputs include the final video, thumbnails, and Director report. The resulting
private Kaggle dataset/kernel are run-scoped; remove them from Kaggle after the
GitHub workflow has downloaded the output if they are no longer needed.

`start_stage` is useful when a matching package already exists in the current
workflow workspace. GitHub-hosted runners are ephemeral, so it does not restore
packages from a previous workflow run. Hybrid mode starts within Stages 1-5;
Stages 6-8 always execute in Kaggle.
