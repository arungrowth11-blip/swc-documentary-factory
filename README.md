# SOVEREIGN WEALTH CORP — Auto Documentary System

## Status
- [x] Day 1 Part A: Folders + Vault
- [ ] Day 1 Part B: Python
- [ ] Day 1 Part C: FFmpeg
- [ ] Day 1 Part D: Test Script

## Factory quickstart

The production runner is [`factory/v13.py`](./factory/v13.py). It validates
configuration before work begins and records per-stage completion markers in
the selected video's working folder.

```powershell
.\venv_tts\Scripts\python.exe factory\v13.py factory\config_video2.yaml --dry-run
.\venv_tts\Scripts\python.exe factory\v13.py factory\config_video2.yaml
.\venv_tts\Scripts\python.exe factory\v13.py factory\config_video2.yaml --from 5
.\venv_tts\Scripts\python.exe factory\v13.py factory\config_video2.yaml --stage 6 --force
.\venv_tts\Scripts\python.exe factory\v13.py --list-stages
.\venv_tts\Scripts\python.exe factory\v13.py factory\config_video2.yaml --diagnose
```

Use a Python environment with the project's installed pipeline dependencies.
API credentials belong in `C:\SWC\config\.env`; never paste them into YAML or
logs. The YouTube upload script is a separate, guarded manual step and is not
started by the factory runner.

Script generation discovers available Groq, Gemini, and OpenRouter models at
startup and caches each provider's ordered model list for 24 hours under
`factory\cache`. Shot-count bounds are computed from `video.target_minutes` and
`video.shots_per_minute_min` / `video.shots_per_minute_max`; the supplied
11-minute, 5-8 shots-per-minute settings produce 55-88 shots. If a generation
retry still undershoots, missing visuals are derived from narration beats and
the completed package is validated again before it can be saved.

See [Architecture](./docs/ARCHITECTURE.md) and
[Troubleshooting](./docs/TROUBLESHOOTING.md) for recovery and diagnostics.
See the [master audit](./docs/MASTER_AUDIT.md) for the rule-by-rule compliance
matrix and remaining production gaps.

## Smart Media Vault
Har clip ek baar download hota hai, phir hamesha reuse hota hai.

### Vault Structure
- vault/pexels/ → Stock footage (category-wise)
- vault/ai_clips/ → AI generated clips
- vault/music/ → Background music
- vault/sfx/ → Sound effects
- vault_index/ → Metadata database

### Smart Features
1. Auto-tagging (Gemini Vision)
2. Deduplication (duplicate download nahi hoga)
3. Usage tracking (overused clips avoid)
4. Smart search (topic ke hisaab se best clips)
5. Quality scoring

## Video Structure
- Hook: 0:00-0:15
- Act 1: 0:15-2:00
- Act 2: 2:00-5:00
- Act 3: 5:00-8:00
- Climax: 8:00-9:00
- Reframe: 9:00-9:30
- CTA (Like/Subscribe): 9:30-10:00