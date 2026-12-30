from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest

from apex.core.config_loader import load_channel_config
from apex.core import secrets_registry
from apex.core.editorial_linter import lint_script, normalize_for_tts
from apex.core.phase_a_runner import PhaseARunner
from apex.core.schema import DirectorCheckResult, EngineType, LanguageTrack, MoodTag, ShotSpec, WordTimestamp
from apex.core.script_tournament import ResearchDossier, ScriptTournamentEngine, fetch_live_research
from apex.core.timeline_builder import build_audio_first_timeline, save_master_timeline
from apex.providers.llm.router import FreeTierLLMRouter
from apex.providers.tts.engine import DualLanguageVoiceEngine

REPO_ROOT = Path(__file__).resolve().parents[1]


def config():
    return load_channel_config("swc_documentary", repo_root=REPO_ROOT)


def compliant_script() -> str:
    return (
        "In 2021, Meridian Holdings routed 4 billion dollars through a structure that looked ordinary, yet the control sat elsewhere. "
        "The filings describe the mechanism, not a secret handshake. Who could move the money without owning the assets? "
        "The answer sits in voting rights and custody records. Why did the public balance sheet tell only half the story? "
        "A later disclosure showed how the arrangement changed the risk. Which institution carried the final exposure? "
        "The documents identify the parties and the dates, while leaving several motives unproven."
    )


def vision_result():
    return {"no_watermark_or_logo": True, "no_deformed_anatomy_or_gibberish_text": True,
        "matches_narration_and_mood": True, "matches_visual_bible_palette": True,
        "sharp_and_cinematic_framing": True, "fix_instruction": ""}


def test_normalize_for_tts_expands_money_percentages_and_years():
    value = "**In 2021**, $1.5B, $400M, $50K, $0, $120 and 23% or 3.5%. [PAUSE] " + chr(96) + "Continue" + chr(96) + "."
    result = normalize_for_tts(value)
    for expected in ("twenty twenty one", "one point five billion dollars", "four hundred million dollars",
                     "fifty thousand dollars", "zero dollars", "one hundred twenty dollars",
                     "twenty three percent", "three point five percent"):
        assert expected in result
    assert "PAUSE" not in result and "**" not in result and chr(96) not in result


def test_normalize_for_tts_preserves_hindi_unicode_and_strips_markup():
    result = normalize_for_tts("## **यह एक कहानी है** [CLIMAX SILENCE] और आगे बढ़ती है।", lang="hi")
    assert "यह एक कहानी है" in result and "और आगे बढ़ती है" in result
    assert "CLIMAX" not in result and "**" not in result


def test_lint_script_catches_editorial_and_truth_failures():
    bad = ("In 2021, the company moved 5 billion dollars, but imagine the shocking result. "
           "I personally witnessed the criminal executive hide the revenue of 10 million in pure profit. "
           "Who signed it? What changed? Why was it hidden?")
    errors = lint_script(bad, config(), skip_length_check=True)
    assert any("Banned cliché" in error for error in errors)
    assert any("Truth Rule" in error for error in errors)
    assert any("Legal Attribution" in error for error in errors)
    assert any("Financial Terminology" in error for error in errors)


def test_lint_script_catches_insider_interview_and_open_loop_spacing():
    text = "In 2021, one fund changed its structure, yet the reason remained unclear. " + ("Facts matter. " * 510) + "Who approved it? What did the filing show? Why did the date matter?"
    assert any("Open Loops" in error for error in lint_script(text, config(), skip_length_check=True))
    insider = "In 2021, two filings mattered, yet I worked at a family office. Who knew? What changed? Why?"
    assert any("Truth Rule" in error for error in lint_script(insider, config(), skip_length_check=True))
    interview = "In 2021, three records conflicted, but we interviewed the chair. Who? What? Why?"
    assert any("Truth Rule" in error for error in lint_script(interview, config(), skip_length_check=True))


def test_lint_script_passes_compliant_short_swc_script():
    assert lint_script(compliant_script(), config(), skip_length_check=True) == []


@pytest.mark.parametrize("status", [401, 402, 403])
def test_router_trips_session_circuit_breaker_and_fails_over(status):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "openrouter.ai":
            return httpx.Response(status, json={"error": "credential or billing disabled"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "free provider survived"}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(client, env={"OPENROUTER_API_KEY": "test-openrouter", "GROQ_API_KEY": "test-groq"}, min_interval_sec=0)
    text, provider = router.generate_text("system", "hello", preferred_providers=["openrouter"], max_tokens=20)
    assert text == "free provider survived" and provider == "groq"
    assert "openrouter" in router.exhausted
    assert calls == ["openrouter.ai", "api.groq.com"]
    client.close()


def test_router_rejects_any_non_free_openrouter_model():
    with pytest.raises(ValueError, match=":free"):
        FreeTierLLMRouter(env={"OPENROUTER_API_KEY": "x"}, model_overrides={"openrouter": ["deepseek/deepseek-chat"]})


def test_router_extracts_json_from_fenced_and_prefixed_content():
    fences = chr(96) * 3
    raw = "Result follows:\n" + fences + "json\n" + json.dumps({"score": 7}) + "\n" + fences
    assert FreeTierLLMRouter.extract_json_payload(raw) == {"score": 7}
    assert FreeTierLLMRouter.extract_json_payload("text [1, 2, 3] end") == [1, 2, 3]


def test_router_audit_image_grid_validates_director_models_offline():
    expected = [vision_result() for _ in range(4)]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert "inline_data" in json.dumps(body) or "image_url" in json.dumps(body)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(expected)}]}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(client, env={"GEMINI_API_KEY": "test-gemini"}, min_interval_sec=0)
    result = router.audit_image_grid(b"fake-contact-sheet", "image/jpeg",
        ["boardroom", "ledger", "bank facade", "document close-up"], config().visual_bible)
    assert len(result) == 4
    assert all(isinstance(item, DirectorCheckResult) and item.passed for item in result)
    client.close()


def test_fetch_live_research_uses_mocked_wikipedia_endpoints():
    seen_user_agents = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_user_agents.append(request.headers.get("user-agent", ""))
        if request.url.path.endswith("/w/api.php"):
            return httpx.Response(200, json=["trust", ["Sovereign Wealth Fund"], ["fund description"], ["https://en.wikipedia.org/wiki/Sovereign_Wealth_Fund"]])
        return httpx.Response(200, json={"title": "Sovereign Wealth Fund",
            "extract": "In 2008 the sovereign wealth fund was established by a national government.",
            "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Sovereign_Wealth_Fund"}}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    dossier = fetch_live_research("sovereign wealth fund", client)
    assert dossier.verified_facts[0]["source_id"] == "SRC_01"
    assert dossier.years == ["2008"] and "Sovereign Wealth Fund" in dossier.entities
    assert seen_user_agents and all("APEX-Studio-Engine" in value for value in seen_user_agents)
    client.close()


class FakeTournamentRouter:
    extract_json_payload = staticmethod(FreeTierLLMRouter.extract_json_payload)

    def __init__(self):
        self.rewrites = 0

    def generate_tournament_drafts(self, system_prompt, user_prompt, *, max_competitors=3):
        return [
            {"provider": "gemini", "text": "In 2021, one filing changed the picture, but imagine a twist. Who signed it? What moved? Why?"},
            {"provider": "groq", "text": compliant_script()},
            {"provider": "sambanova", "text": compliant_script()},
        ][:max_competitors]

    def generate_text(self, system_prompt, user_prompt, **kwargs):
        if "Head Director Judge" in user_prompt:
            return json.dumps({"winner_provider": "gemini",
                "script_en": "In 2021, one filing changed the picture, but imagine a twist. Who signed it? What moved? Why?",
                "acts": ["Hook", "Climax"]}), "groq"
        self.rewrites += 1
        return compliant_script(), "gemini"


def test_script_tournament_runs_three_agent_judge_and_targeted_rewrite():
    router = FakeTournamentRouter()
    result = ScriptTournamentEngine(router).run_script_tournament(
        "A sovereign wealth fund", config(), ResearchDossier(topic="A sovereign wealth fund"), skip_length_check=True)
    assert result["winner_provider"] == "gemini" and result["script_en"] == compliant_script()
    assert result["linter_warnings"] == [] and router.rewrites == 1 and len(result["acts"]) == 2


def test_natural_hindi_translation_preserves_one_to_one_block_count():
    class TranslationRouter(FakeTournamentRouter):
        def generate_text(self, system_prompt, user_prompt, **kwargs):
            count = len(FreeTierLLMRouter.extract_json_payload(user_prompt.split("\n", 1)[-1]))
            return json.dumps(["यह स्वाभाविक हिंदी वाक्य है।" for _ in range(count)], ensure_ascii=False), "groq"

    blocks = ["The board approved the plan.", "The filing arrived two days later.", "The risk remained with the lender."]
    translated = ScriptTournamentEngine(TranslationRouter()).translate_to_natural_hindi(blocks, config())
    assert len(translated) == len(blocks) and all("हिंदी" in block for block in translated)


def _scene_prompt_dict():
    return {
        "subject_and_action": "A central banker studies an old ledger beneath a desk lamp.",
        "environment_and_props": "Dark oak boardroom with archival papers and brass lamp.",
        "camera_lens_and_angle": "Low angle 50mm anamorphic close medium frame.",
        "lighting_and_atmosphere": "Warm tungsten rim light against cold slate shadows.",
        "depth_layers": {"foreground": "Out-of-focus paper edge near the lens.",
            "midground": "Sharp central banker and open ledger.", "background": "Tall dark windows overlooking a city skyline."},
        "color_grade_notes": "Obsidian blacks with restrained gold highlights.", "camera_move": "slow_dolly_in",
    }


def test_scene_director_caps_hero_shots_and_defaults_to_reusable_cta():
    raw_shots = [
        {"shot_id": "S001", "act": "Hook", "mood": "hook_intrigue", "engine": "hero_i2v", "start_sec": 0, "end_sec": 5, "narration_en": "The ledger opened in silence.", "scene_prompt": _scene_prompt_dict()},
        {"shot_id": "S002", "act": "Investigation", "mood": "investigation", "engine": "hero_i2v", "start_sec": 5, "end_sec": 10, "narration_en": "The second record changed everything.", "scene_prompt": _scene_prompt_dict()},
        {"shot_id": "S003", "act": "CTA", "mood": "cta", "engine": "parallax_25d", "start_sec": 10, "end_sec": 14, "narration_en": "Subscribe for the next investigation.", "scene_prompt": _scene_prompt_dict()},
    ]
    class SceneRouter(FakeTournamentRouter):
        def generate_text(self, system_prompt, user_prompt, **kwargs):
            return json.dumps(raw_shots), "gemini"
    cfg = config().model_copy(update={"max_hero_i2v_shots": 1})
    shots = ScriptTournamentEngine(SceneRouter()).direct_cinema_scenes("narration", None, cfg, ResearchDossier(topic="topic"))
    assert shots[0].engine == EngineType.HERO_I2V and shots[1].engine == EngineType.PARALLAX_25D
    assert shots[-1].engine == EngineType.REUSABLE_ASSET and shots[-1].reusable_asset_key == "cta_outro"


def test_scene_director_promotes_peak_for_five_shot_smoke_test_when_llm_omits_climax():
    scenes = [
        ("S001", "Hook", "hook_intrigue"),
        ("S002", "Investigation", "investigation"),
        ("S003", "Evidence", "investigation"),
        ("S004", "Peak evidence", "reveal"),
        ("S005", "Reflection", "reflection"),
    ]
    raw_shots = [
        {
            "shot_id": shot_id,
            "act": act,
            "mood": mood,
            "engine": "parallax_25d",
            "start_sec": index * 5,
            "end_sec": (index + 1) * 5,
            "narration_en": f"The documentary examines scene number {index + 1}.",
            "scene_prompt": _scene_prompt_dict(),
        }
        for index, (shot_id, act, mood) in enumerate(scenes)
    ]

    class FiveShotSmokeRouter(FakeTournamentRouter):
        def __init__(self):
            super().__init__()
            self.prompts = []

        def generate_text(self, system_prompt, user_prompt, **kwargs):
            self.prompts.append(user_prompt)
            return json.dumps({"shots": raw_shots}), "gemini"

    router = FiveShotSmokeRouter()
    shots = ScriptTournamentEngine(router).direct_cinema_scenes(
        "The documentary follows five connected evidence beats.", None, config(),
        ResearchDossier(topic="five-shot smoke test"),
    )

    assert len(shots) == 5
    assert shots[3].shot_id == "S004"
    assert shots[3].mood == MoodTag.CLIMAX
    assert shots[-1].mood == MoodTag.CTA
    assert shots[-1].engine == EngineType.REUSABLE_ASSET
    assert "At least ONE non-CTA shot" in router.prompts[0]
    assert "mood='climax'" in router.prompts[0]


def test_scene_director_honors_force_custom_cta_override():
    raw = [{"shot_id": "S001", "act": "CTA", "mood": "cta", "engine": "parallax_25d",
        "start_sec": 0, "end_sec": 4, "narration_en": "Subscribe for our next investigation.", "scene_prompt": _scene_prompt_dict()}]
    class SceneRouter(FakeTournamentRouter):
        def generate_text(self, system_prompt, user_prompt, **kwargs):
            return json.dumps(raw), "gemini"
    shots = ScriptTournamentEngine(SceneRouter()).direct_cinema_scenes("narration", None, config(),
        ResearchDossier(topic="topic"), force_custom_cta=True)
    assert shots[-1].engine == EngineType.PARALLAX_25D and shots[-1].force_custom_cta is True


class FakeEdgeCommunicate:
    def __init__(self, text, voice, **kwargs):
        self.text, self.voice = text, voice

    async def stream(self):
        yield {"type": "audio", "data": b"mock-mp3-bytes"}
        for index, token in enumerate(["In", "twenty", "twenty", "one."]):
            yield {"type": "WordBoundary", "offset": index * 5_000_000, "duration": 4_000_000, "text": token}


class FakeEdgeModule:
    Communicate = FakeEdgeCommunicate


def test_dual_language_engine_uses_real_edge_word_boundary_ticks_and_writes_subtitles(tmp_path):
    track = DualLanguageVoiceEngine(edge_tts_module=FakeEdgeModule()).synthesize_track(
        "In 2021 the hidden ledger changed the story.", "en", config(), tmp_path)
    assert track.voice_provider == "edge_tts"
    assert track.words[0].start_sec == 0.0 and track.words[0].end_sec == 0.4
    assert track.words[1].start_sec == 0.5 and track.duration_sec == 1.9
    assert Path(track.audio_path).read_bytes() == b"mock-mp3-bytes"
    assert Path(track.subtitle_path).exists()
    ass = tmp_path / "voice_en.ass"
    assert ass.exists() and "[Events]" in ass.read_text(encoding="utf-8")
    assert "00:00:00,000 -->" in Path(track.subtitle_path).read_text(encoding="utf-8")


def test_audio_first_timeline_has_exact_word_cuts_no_gaps_and_json_roundtrip(tmp_path):
    tokens = ["The", "hidden", "sovereign", "empire", "started", "moving", "money", "but",
        "the", "money", "never", "vanished", "and", "who", "controlled", "ledger"]
    word_stamps = [WordTimestamp(word=word, start_sec=i * 0.35, end_sec=i * 0.35 + 0.25) for i, word in enumerate(tokens)]
    track = LanguageTrack(lang_code="en",
        narration_text="The hidden sovereign empire started moving money but the money never vanished and who controlled ledger.",
        voice_provider="edge_tts", voice_id="test-voice", audio_path="voice_en.mp3", duration_sec=6.0, words=word_stamps)
    queries = ["archival ledger close up", "sovereign wealth boardroom interior", "financial document evidence"]
    shots = [
        ShotSpec(shot_id="S001", act="Hook", mood=MoodTag.HOOK_INTRIGUE, engine=EngineType.STOCK_SEMANTIC,
            start_sec=0, end_sec=2, narration_en="The hidden sovereign empire started moving money", search_queries=queries),
        ShotSpec(shot_id="S002", act="Climax", mood=MoodTag.CLIMAX, engine=EngineType.STOCK_SEMANTIC,
            start_sec=2, end_sec=4, narration_en="but the money never vanished", search_queries=queries),
        ShotSpec(shot_id="S003", act="CTA", mood=MoodTag.CTA, engine=EngineType.REUSABLE_ASSET,
            start_sec=4, end_sec=6, narration_en="and who controlled ledger", reusable_asset_key="cta_outro"),
    ]
    timeline = build_audio_first_timeline("swc_0001", "Sovereign wealth", config(), track, {}, shots)
    assert timeline.shots[0].start_sec == 0.0
    assert timeline.shots[0].end_sec == timeline.shots[1].start_sec
    assert timeline.shots[1].end_sec == timeline.shots[2].start_sec
    assert timeline.shots[-1].end_sec == 6.0
    assert timeline.climax_silence_window == {"start_sec": 0.45, "end_sec": 2.45}
    saved = save_master_timeline(timeline, tmp_path / "timeline.json")
    restored = type(timeline).model_validate_json(saved.read_text(encoding="utf-8"))
    assert restored.model_dump() == timeline.model_dump()


def test_audio_first_timeline_promotes_peak_and_bounds_silence_window_without_director_climax():
    tokens = ["The", "hidden", "ledger", "revealed", "a", "second",
              "ownership", "structure", "behind", "the", "transfer", "today"]
    word_stamps = [
        WordTimestamp(word=word, start_sec=index * 0.8, end_sec=index * 0.8 + 0.4)
        for index, word in enumerate(tokens)
    ]
    track = LanguageTrack(
        lang_code="en",
        narration_text="The hidden ledger revealed a second ownership structure behind the transfer today.",
        voice_provider="edge_tts",
        voice_id="test-voice",
        duration_sec=10.0,
        words=word_stamps,
    )
    shot_specs = [
        ("S001", "Hook", MoodTag.HOOK_INTRIGUE, "The hidden"),
        ("S002", "Investigation", MoodTag.INVESTIGATION, "ledger revealed"),
        ("S003", "Evidence", MoodTag.INVESTIGATION, "a second"),
        ("S004", "Turning point", MoodTag.TENSION, "ownership structure"),
        ("S005", "Outro", MoodTag.CTA, "behind the transfer"),
    ]
    queries = ["archival ledger close up", "financial disclosure evidence"]
    shots = [
        ShotSpec(
            shot_id=shot_id,
            act=act,
            mood=mood,
            engine=EngineType.REUSABLE_ASSET if mood == MoodTag.CTA else EngineType.PARALLAX_25D,
            start_sec=0.0,
            end_sec=10.0,
            narration_en=narration,
            scene_prompt=None if mood == MoodTag.CTA else _scene_prompt_dict(),
            reusable_asset_key="cta_outro" if mood == MoodTag.CTA else None,
            search_queries=queries,
        )
        for shot_id, act, mood, narration in shot_specs
    ]

    timeline = build_audio_first_timeline(
        "swc_smoke_01", "Five-shot audio-first smoke test", config(), track, {}, shots
    )

    promoted = next(shot for shot in timeline.shots if shot.mood == MoodTag.CLIMAX)
    assert promoted.shot_id == "S004"
    window = timeline.climax_silence_window
    assert window is not None
    assert 0.0 <= window["start_sec"] < window["end_sec"] <= track.duration_sec
    assert window == {"start_sec": 2.8, "end_sec": 4.8}
    assert all(shot.start_sec >= 0.0 and shot.end_sec >= shot.start_sec for shot in timeline.shots)


def test_audio_first_timeline_omits_silence_window_for_ultra_short_climax_without_negative_times():
    track = LanguageTrack(
        lang_code="en",
        narration_text="A very brief spoken line.",
        voice_provider="edge_tts",
        voice_id="test-voice",
        duration_sec=0.4,
        words=[
            WordTimestamp(word="A", start_sec=0.0, end_sec=0.08),
            WordTimestamp(word="very", start_sec=0.1, end_sec=0.18),
            WordTimestamp(word="brief", start_sec=0.2, end_sec=0.28),
            WordTimestamp(word="line", start_sec=0.3, end_sec=0.38),
        ],
    )
    shot = ShotSpec(
        shot_id="S001",
        act="Opening",
        mood=MoodTag.INVESTIGATION,
        engine=EngineType.PARALLAX_25D,
        start_sec=0.0,
        end_sec=0.4,
        narration_en="A very brief spoken line.",
        scene_prompt=_scene_prompt_dict(),
    )

    timeline = build_audio_first_timeline(
        "swc_short_01", "Ultra-short audio test", config(), track, {}, [shot]
    )

    assert timeline.shots[0].mood == MoodTag.CLIMAX
    assert timeline.climax_silence_window is None
    assert all(
        shot.start_sec >= 0.0 and shot.end_sec >= 0.0
        for shot in timeline.shots
    )


def _all_llm_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for provider in FreeTierLLMRouter.PROVIDER_ORDER:
        definition = FreeTierLLMRouter.PROVIDERS[provider]
        env[definition["key_env"]] = f"test-{provider}"
        for alias in definition.get("key_envs", ()):
            env[alias] = f"test-{provider}-alias"
        account_env = definition.get("account_env")
        if account_env:
            env[account_env] = f"test-{provider}-account"
    return env


def test_tournament_continues_after_first_providers_fail_and_uses_later_providers(tmp_path: Path) -> None:
    calls: list[tuple[str, str, str]] = []
    statuses = {
        "generativelanguage.googleapis.com": 404,
        "api.groq.com": 429,
        "openrouter.ai": 404,
        "api.deepseek.com": 404,
        "api.cloudflare.com": 404,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        provider = request.url.host
        if request.method == "GET":
            if provider == "generativelanguage.googleapis.com":
                return httpx.Response(200, json={"models": [{
                    "name": "models/gemini-2.5-flash-dynamic",
                    "supportedGenerationMethods": ["generateContent"],
                }]})
            if provider == "openrouter.ai":
                return httpx.Response(200, json={"data": [
                    {"id": "test/paid-model"},
                    {"id": "test/free-model:free"},
                ]})
            return httpx.Response(200, json={"data": []})
        model = json.loads(request.content).get("model", "gemini-url")
        calls.append((provider, model, request.method))
        if provider in statuses:
            return httpx.Response(statuses[provider], json={"error": f"{provider} model unavailable"})
        return httpx.Response(200, json={"choices": [{"message": {"content":
            f"Draft supplied by {provider}."}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(client, env=_all_llm_env(), min_interval_sec=0,
        sleep=lambda _seconds: None, cache_dir=tmp_path)
    try:
        drafts = router.generate_tournament_drafts("system", "write draft", max_competitors=3)
    finally:
        client.close()

    assert [item["provider"] for item in drafts] == ["mistral", "hf_router", "nvidia_nim"]
    called_hosts = [item[0] for item in calls]
    assert "api.cloudflare.com" in called_hosts
    assert "api.deepseek.com" in called_hosts
    assert "api.mistral.ai" in called_hosts
    assert "router.huggingface.co" in called_hosts
    assert "integrate.api.nvidia.com" in called_hosts
    assert "api.groq.com" in called_hosts
    assert "api.sambanova.ai" not in called_hosts
    assert "cloud.olakrutrim.com" not in called_hosts
    assert any(item["provider"] == "gemini" and item["status"] == "HTTP 404"
               for item in router.failure_diagnostics)
    assert any(item["provider"] == "openrouter" and item["status"] == "HTTP 404"
               for item in router.failure_diagnostics)


def test_tournament_zero_success_error_contains_all_provider_diagnostics(tmp_path: Path) -> None:
    statuses = {
        "generativelanguage.googleapis.com": 404,
        "api.groq.com": 429,
        "openrouter.ai": 404,
        "api.deepseek.com": 404,
        "api.cloudflare.com": 429,
        "api.mistral.ai": 404,
        "router.huggingface.co": 404,
        "integrate.api.nvidia.com": 404,
        "api.sambanova.ai": 402,
        "cloud.olakrutrim.com": 404,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            if request.url.host == "generativelanguage.googleapis.com":
                return httpx.Response(200, json={"models": []})
            return httpx.Response(200, json={"data": []})
        return httpx.Response(statuses[request.url.host],
            json={"error": f"safe diagnostic for {request.url.host}"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(client, env=_all_llm_env(), min_interval_sec=0,
        sleep=lambda _seconds: None, cache_dir=tmp_path)
    try:
        with pytest.raises(RuntimeError) as raised:
            router.generate_tournament_drafts("system", "write draft", max_competitors=3)
    finally:
        client.close()

    message = str(raised.value)
    for provider in FreeTierLLMRouter.TOURNAMENT_ORDER:
        assert f"provider={provider}" in message
        assert "model=" in message
        assert "status=HTTP " in message
        assert "snippet=" in message
    assert "HTTP 404" in message
    assert "HTTP 429" in message
    assert "HTTP 402" in message
    assert "safe diagnostic" in message


def test_gemini_discovers_current_flash_model_after_default_404(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path.endswith("/v1beta/models")
            assert request.headers.get("x-goog-api-key") == "test-gemini"
            return httpx.Response(200, json={"models": [
                {"name": "models/gemini-2.5-flash-retired", "supportedGenerationMethods": ["embedContent"]},
                {"name": "models/gemini-2.5-flash-current", "supportedGenerationMethods": ["generateContent"]},
            ]})
        model = request.url.path.split("/models/", 1)[1].split(":")[0]
        calls.append((model, request.method))
        if model == "expired-gemini-model":
            return httpx.Response(404, json={"error": "model no longer exists"})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "Reply OK"}]}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env={"GEMINI_API_KEY": "test-gemini"}, min_interval_sec=0,
        model_overrides={"gemini": ["expired-gemini-model"]}, cache_dir=tmp_path,
    )
    try:
        text, provider = router.generate_text("system", "Reply OK", preferred_providers=["gemini"], max_tokens=16)
    finally:
        client.close()
    assert provider == "gemini" and text == "Reply OK"
    assert [model for model, _ in calls] == ["expired-gemini-model", "gemini-2.5-flash-current"]
    assert (tmp_path / "llm_models_gemini.json").is_file()


def test_openrouter_dynamic_discovery_never_selects_non_free_models(tmp_path: Path) -> None:
    calls: list[tuple[str, str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/api/v1/models"
            return httpx.Response(200, json={"data": [
                {"id": "provider/paid-chat"},
                {"id": "provider/free-chat:free"},
            ]})
        payload = json.loads(request.content)
        model = payload["model"]
        calls.append((model, request.headers.get("HTTP-Referer", ""), request.headers.get("X-Title", "")))
        if model == "expired/default:free":
            return httpx.Response(404, json={"error": "model missing"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Free model answered."}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env={"OPENROUTER_API_KEY": "test-openrouter"}, min_interval_sec=0,
        model_overrides={"openrouter": ["expired/default:free"]}, cache_dir=tmp_path,
    )
    try:
        text, provider = router.generate_text("system", "Reply OK", preferred_providers=["openrouter"], max_tokens=16)
    finally:
        client.close()
    assert provider == "openrouter" and text == "Free model answered."
    assert [model for model, _, _ in calls] == ["expired/default:free", "provider/free-chat:free"]
    assert all(model.endswith(":free") for model, _, _ in calls)
    assert all(referer and title == "APEX Studio Engine" for _, referer, title in calls)
    assert (tmp_path / "llm_models_openrouter.json").is_file()


def test_sambanova_mistral_and_nvidia_discover_instruct_models_on_404(tmp_path: Path) -> None:
    endpoints = {
        "sambanova": ("api.sambanova.ai", "fresh-sambanova-instruct"),
        "mistral": ("api.mistral.ai", "fresh-mistral-instruct"),
        "nvidia_nim": ("integrate.api.nvidia.com", "fresh-nvidia-instruct"),
    }
    env = {FreeTierLLMRouter.PROVIDERS[name]["key_env"]: f"test-{name}" for name in endpoints}
    for name, (_host, model_id) in endpoints.items():
        posts: list[str] = []

        def handler(request: httpx.Request, *, provider=name, fresh_model=model_id) -> httpx.Response:
            if request.method == "GET":
                assert request.url.path.endswith("/models")
                return httpx.Response(200, json={"data": [{"id": fresh_model, "status": "active"}]})
            model = json.loads(request.content)["model"]
            posts.append(model)
            if model == FreeTierLLMRouter.PROVIDERS[provider]["text"][0]:
                return httpx.Response(404, json={"error": "stale default"})
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        router = FreeTierLLMRouter(client, env=env, min_interval_sec=0, cache_dir=tmp_path / name)
        try:
            text, used = router.generate_text("system", "Reply OK", preferred_providers=[name], max_tokens=12)
        finally:
            client.close()
        assert used == name and text == "OK"
        assert posts == [FreeTierLLMRouter.PROVIDERS[name]["text"][0], model_id]


def test_script_tournament_extracts_json_wrapped_and_plain_text_drafts() -> None:
    router = FakeTournamentRouter()
    narration = compliant_script()
    wrapped = json.dumps({"script_en": narration, "acts": ["Hook", "Investigation"]})
    assert ScriptTournamentEngine._extract_draft_text(wrapped, router) == narration
    assert ScriptTournamentEngine._extract_draft_text(narration, router) == narration
    assert ScriptTournamentEngine._extract_draft_text("Narration:\n" + narration, router) == narration


def test_phase_a_smoke_test_passes_skip_length_check_to_tournament(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import apex.core.phase_a_runner as phase_runner_module

    captured: dict[str, Any] = {}

    class RecordingTournament:
        def __init__(self, router: Any) -> None:
            pass

        def run_script_tournament(self, topic: str, cfg: Any, dossier: Any, *, skip_length_check: bool = False):
            captured["skip_length_check"] = skip_length_check
            return {"script_en": compliant_script(), "acts": [compliant_script()], "winner_provider": "gemini"}

        def translate_to_natural_hindi(self, blocks: list[str], cfg: Any) -> list[str]:
            return list(blocks)

    monkeypatch.setattr(phase_runner_module, "ScriptTournamentEngine", RecordingTournament)
    runner = PhaseARunner(
        "A smoke-test topic", channel="swc_documentary", work_dir=tmp_path,
        env={}, mode="smoke_test_60s",
    )
    runner._dossier = ResearchDossier(topic="A smoke-test topic")
    runner._script()
    assert captured["skip_length_check"] is True


def test_apex_studio_step_wires_every_provider_secret_and_runs_nonfatal_probe() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "apex_studio_run.yml").read_text(encoding="utf-8")
    probe = workflow.split("- name: Probe configured LLM providers", 1)[1].split("- name: Build and validate Phase A", 1)[0]
    phase_step = workflow.split("- name: Build and validate Phase A secret-free bundle", 1)[1].split("- name: Persist used topic", 1)[0]
    assert "continue-on-error: true" in probe
    assert "python -m apex.providers.llm.router --probe" in probe
    required = (
        "GEMINI_API_KEY", "GROQ_API_KEY", "SAMBANOVA_API_KEY", "OPENROUTER_API_KEY",
        "MISTRAL_API_KEY", "DEEPSEEK_API_KEY", "NVIDIA_API_KEY", "KRUTRIM_API_KEY",
        "CF_ACCOUNT_ID", "CF_API_TOKEN", "HF_TOKEN", "PIXABAY_API_KEY",
        "COVERR_API_KEY", "APIFY_TOKEN", "PEXELS_API_KEY",
    )
    for name in required:
        assert f"{name}: ${{{{ secrets.{name} }}}}" in phase_step
    assert "GITHUB_TOKEN" not in probe
    assert "GITHUB_TOKEN" not in phase_step
    assert "models: read" not in workflow


def test_router_probe_cli_is_informational_and_reports_configured_provider_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import apex.providers.llm.router as router_module

    class ProbeRouter:
        PROVIDER_ORDER = ("gemini", "groq")
        PROVIDERS = {
            "gemini": {"key_env": "GEMINI_API_KEY"},
            "groq": {"key_env": "GROQ_API_KEY"},
        }
        available = {"gemini"}
        failure_diagnostics: list[dict[str, str]] = []
        last_successful_models = {"gemini": "gemini-flash-live"}

        def __init__(self, *, request_timeout: float) -> None:
            assert request_timeout == 10.0

        def _generate_from_provider(self, provider: str, *args: Any, **kwargs: Any) -> str:
            assert provider == "gemini"
            return "OK"

        def close(self) -> None:
            return None

    monkeypatch.setattr(router_module, "FreeTierLLMRouter", ProbeRouter)
    assert router_module.main(["--probe"]) == 0
    output = capsys.readouterr().out
    assert "gemini" in output and "OK" in output and "gemini-flash-live" in output
    assert "groq" in output and "SKIP" in output and "GROQ_API_KEY=MISSING" in output



class FakeSentenceBoundaryCommunicate:
    seen_boundaries: list[Any] = []

    def __init__(self, text, voice, rate=None, pitch=None, boundary=None):
        self.text, self.voice = text, voice
        self.boundary = boundary
        self.seen_boundaries.append(boundary)

    async def stream(self):
        yield {"type": "audio", "data": b"sentence-boundary-mp3"}
        yield {"type": "SentenceBoundary", "offset": 0, "duration": 20_000_000,
               "text": "First sentence explains the measured window."}
        yield {"type": "SentenceBoundary", "offset": 20_000_000, "duration": 30_000_000,
               "text": "Second sentence explains another measured window."}


class FakeSentenceBoundaryEdgeModule:
    Communicate = FakeSentenceBoundaryCommunicate


def test_edge_tts_sentence_boundary_only_builds_monotonic_word_timestamps_and_subtitles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeSentenceBoundaryCommunicate.seen_boundaries = []
    monkeypatch.setattr(
        DualLanguageVoiceEngine, "_probe_audio_duration",
        staticmethod(lambda _path: 5.0),
    )
    text = "First sentence explains the measured window. Second sentence explains another measured window."
    track = DualLanguageVoiceEngine(
        edge_tts_module=FakeSentenceBoundaryEdgeModule()
    ).synthesize_track(text, "en", config(), tmp_path)

    assert FakeSentenceBoundaryCommunicate.seen_boundaries == ["WordBoundary"]
    assert track.duration_sec == pytest.approx(5.0)
    assert track.words[0].start_sec == pytest.approx(0.0)
    assert track.words[-1].end_sec == pytest.approx(5.0)
    assert all(left.end_sec <= right.start_sec + 1e-6
               for left, right in zip(track.words, track.words[1:]))
    assert all(0.0 <= word.start_sec <= word.end_sec <= 5.0 for word in track.words)
    assert Path(track.subtitle_path).is_file()
    assert (tmp_path / "voice_en.ass").is_file()


class FakeZeroBoundaryCommunicate:
    calls: list[str] = []

    def __init__(self, text, voice, **kwargs):
        self.text, self.voice = text, voice
        self.calls.append(text)

    async def stream(self):
        yield {"type": "audio", "data": b"chunk-audio:" + self.text.encode("utf-8")}


class FakeZeroBoundaryEdgeModule:
    Communicate = FakeZeroBoundaryCommunicate


def test_edge_tts_zero_boundaries_uses_ffprobe_measured_sentence_concat_and_writes_subtitles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeZeroBoundaryCommunicate.calls = []
    durations = {"chunk_000.mp3": 1.25, "chunk_001.mp3": 1.75, "voice_en.mp3": 3.0}
    monkeypatch.setattr(
        DualLanguageVoiceEngine, "_probe_audio_duration",
        staticmethod(lambda path: durations.get(Path(path).name)),
    )
    monkeypatch.setattr(
        "apex.providers.tts.engine.shutil.which",
        lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None,
    )
    ffmpeg_calls: list[list[str]] = []

    def fake_ffmpeg(command, **kwargs):
        ffmpeg_calls.append(list(command))
        manifest = Path(command[command.index("-i") + 1])
        entries = manifest.read_text(encoding="utf-8").splitlines()
        assert len(entries) == 2
        assert entries[0].startswith("file '") and entries[1].startswith("file '")
        Path(command[-1]).write_bytes(b"concatenated-real-mp3")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("apex.providers.tts.engine.subprocess.run", fake_ffmpeg)
    text = "First sentence explains the first point. Second sentence explains another point."
    track = DualLanguageVoiceEngine(
        edge_tts_module=FakeZeroBoundaryEdgeModule()
    ).synthesize_track(text, "en", config(), tmp_path)

    assert len(FakeZeroBoundaryCommunicate.calls) == 3
    assert FakeZeroBoundaryCommunicate.calls[0] == track.narration_text
    assert len(ffmpeg_calls) == 1
    assert "-f" in ffmpeg_calls[0] and ffmpeg_calls[0][ffmpeg_calls[0].index("-f") + 1] == "concat"
    assert Path(track.audio_path).read_bytes() == b"concatenated-real-mp3"
    assert track.duration_sec == pytest.approx(3.0)
    assert track.words[0].start_sec == pytest.approx(0.0)
    assert track.words[-1].end_sec == pytest.approx(3.0)
    assert all(left.end_sec <= right.start_sec + 1e-6
               for left, right in zip(track.words, track.words[1:]))
    assert Path(track.subtitle_path).is_file()
    assert (tmp_path / "voice_en.ass").is_file()
    assert " --> " in Path(track.subtitle_path).read_text(encoding="utf-8")


def test_gemini_discovery_filters_non_text_models_and_ranks_text_and_vision_candidates(
    tmp_path: Path
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(200, json={"models": [
            {"name": "models/gemini-2.5-flash-preview-tts", "supportedGenerationMethods": ["generateContent"]},
            {"id": "gemini-3.5-flash-stable", "name": "Gemini Flash Preview TTS", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-2.5-pro-preview-tts", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.5-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/imagen-4.0-generate", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.5-pro", "supportedGenerationMethods": ["embedContent"]},
        ]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env={"GEMINI_API_KEY": "test-gemini"}, min_interval_sec=0,
        cache_dir=tmp_path,
    )
    try:
        text_models = router._discover_provider_models("gemini", vision=False, force_refresh=True)
        vision_models = router._discover_provider_models("gemini", vision=True)
    finally:
        client.close()

    expected = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash"]
    assert text_models == expected
    assert vision_models == expected
    assert router._models["gemini"]["text"] == expected
    assert router._models["gemini"]["vision"] == expected
    for excluded in ("gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts", "gemini-embedding-001"):
        assert excluded not in text_models and excluded not in vision_models


def test_nvidia_http_410_discovers_model_promotes_success_and_quarantines_dead_model(
    tmp_path: Path
) -> None:
    old_model = FreeTierLLMRouter.PROVIDERS["nvidia_nim"]["text"][0]
    posts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path.endswith("/models")
            return httpx.Response(200, json={"data": [
                {"id": "fresh-nvidia-instruct", "status": "active",
                 "description": "chat instruct text-generation"}
            ]})
        model = json.loads(request.content)["model"]
        posts.append(model)
        if model == old_model:
            return httpx.Response(410, json={"detail": "model reached end of life"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "NVIDIA recovered"}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env={"NVIDIA_API_KEY": "test-nvidia"}, min_interval_sec=0,
        cache_dir=tmp_path,
    )
    try:
        first, provider = router.generate_text(
            "system", "first request", preferred_providers=["nvidia_nim"], max_tokens=16
        )
        second, second_provider = router.generate_text(
            "system", "next request", preferred_providers=["nvidia_nim"], max_tokens=16
        )
    finally:
        client.close()

    assert provider == second_provider == "nvidia_nim"
    assert first == second == "NVIDIA recovered"
    assert posts == [old_model, "fresh-nvidia-instruct", "fresh-nvidia-instruct"]
    assert old_model in router.dead_models["nvidia_nim"]
    assert router._models["nvidia_nim"]["text"][0] == "fresh-nvidia-instruct"
    cache = json.loads((tmp_path / "models_cache.json").read_text(encoding="utf-8"))
    assert cache["providers"]["nvidia_nim"]["text"][0] == "fresh-nvidia-instruct"


def test_groq_success_promotes_qwen_and_does_not_retry_404_model_in_session(
    tmp_path: Path
) -> None:
    retired = "llama-3.3-70b-versatile"
    posts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"data": [
                {"id": "qwen/qwen3.8-27b", "status": "active", "description": "chat instruct"},
                {"id": retired, "status": "active", "description": "chat instruct"},
            ]})
        model = json.loads(request.content)["model"]
        posts.append(model)
        if model == retired:
            return httpx.Response(404, json={"error": "retired model"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Groq recovered"}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env={"GROQ_API_KEY": "test-groq"}, min_interval_sec=0,
        model_overrides={"groq": [retired, "qwen/qwen3.8-27b"]},
        cache_dir=tmp_path,
    )
    try:
        first, _ = router.generate_text(
            "system", "first request", preferred_providers=["groq"], max_tokens=16
        )
        second, _ = router.generate_text(
            "system", "next request", preferred_providers=["groq"], max_tokens=16
        )
    finally:
        client.close()

    assert first == second == "Groq recovered"
    assert posts == [retired, "qwen/qwen3.8-27b", "qwen/qwen3.8-27b"]
    assert retired in router.dead_models["groq"]
    assert router._models["groq"]["text"][0] == "qwen/qwen3.8-27b"
    cache = json.loads((tmp_path / "models_cache.json").read_text(encoding="utf-8"))
    assert cache["providers"]["groq"]["text"][0] == "qwen/qwen3.8-27b"


def test_openrouter_rotates_across_four_discovered_free_models_after_429_and_never_uses_paid(
    tmp_path: Path
) -> None:
    attempts: list[str] = []
    retryable = {"first/free:free", "second/free:free", "third/free:free"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"data": [
                {"id": "provider/paid-model"},
                {"id": "first/free:free"},
                {"id": "second/free:free"},
                {"id": "third/free:free"},
                {"id": "fourth/free:free"},
            ]})
        model = json.loads(request.content)["model"]
        attempts.append(model)
        if model == "expired/default:free" or model in retryable:
            return httpx.Response(429, json={"error": "free model temporarily rate limited"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "free fallback succeeded"}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env={"OPENROUTER_API_KEY": "test-openrouter"}, min_interval_sec=0,
        sleep=lambda _seconds: None,
        model_overrides={"openrouter": ["expired/default:free"]},
        cache_dir=tmp_path,
    )
    try:
        text, provider = router.generate_text(
            "system", "free fallback", preferred_providers=["openrouter"], max_tokens=24
        )
    finally:
        client.close()

    assert text == "free fallback succeeded" and provider == "openrouter"
    assert attempts == [
        "expired/default:free",
        "first/free:free",
        "second/free:free",
        "third/free:free",
        "fourth/free:free",
    ]
    assert all(model.endswith(":free") for model in attempts)
    assert "provider/paid-model" not in attempts
    assert router._models["openrouter"]["text"][0] == "fourth/free:free"


@pytest.mark.parametrize("status", [400, 404, 410])
def test_groq_vision_discovery_recovers_only_with_multimodal_model(
    tmp_path: Path, status: int
) -> None:
    expected = [vision_result() for _ in range(4)]
    posts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"data": [
                {"id": "qwen/qwen3.8-27b", "description": "text chat model",
                 "architecture": {"modality": "text"}},
                {"id": "meta-llama/llama-4-scout-17b-16e-instruct",
                 "architecture": {"modality": "text+image"}},
                {"id": "meta-llama/llama-4-maverick-17b-128e-instruct",
                 "architecture": {"modality": "text+image"}},
            ]})
        model = json.loads(request.content)["model"]
        posts.append(model)
        if model == "retired/vision-model":
            return httpx.Response(status, json={"error": "vision model no longer usable"})
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(expected)}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env={"GROQ_API_KEY": "test-groq"}, min_interval_sec=0,
        cache_dir=tmp_path,
    )
    router._models["groq"]["vision"] = ["retired/vision-model"]
    try:
        results = router.audit_image_grid(
            b"contact-sheet", "image/jpeg",
            ["panel one", "panel two", "panel three", "panel four"],
            config().visual_bible,
        )
    finally:
        client.close()

    assert len(results) == 4
    assert posts == [
        "retired/vision-model",
        "meta-llama/llama-4-scout-17b-16e-instruct",
    ]


@pytest.mark.parametrize("status", [400, 404, 410])
def test_gemini_vision_audit_discovers_valid_flash_model_after_stale_slug(
    tmp_path: Path, status: int
) -> None:
    expected = [vision_result() for _ in range(4)]
    posts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path.endswith("/v1beta/models")
            return httpx.Response(200, json={"models": [
                {"name": "models/gemini-3.5-flash-lite",
                 "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-3.5-flash",
                 "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-2.5-flash-preview-tts",
                 "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-embedding-001",
                 "supportedGenerationMethods": ["generateContent"]},
            ]})
        model = request.url.path.split("/models/", 1)[1].split(":generateContent", 1)[0]
        posts.append(model)
        if model == "gemini-3.5-flash-lite":
            return httpx.Response(status, json={"error": "stale vision model"})
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(expected)}]}}]
        })

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env={"GEMINI_API_KEY": "test-gemini"}, min_interval_sec=0,
        cache_dir=tmp_path,
    )
    try:
        results = router.audit_image_grid(
            b"2x2-contact-sheet", "image/jpeg",
            ["panel one", "panel two", "panel three", "panel four"],
            config().visual_bible,
        )
    finally:
        client.close()

    assert len(results) == 4
    assert posts == ["gemini-3.5-flash-lite", "gemini-3.5-flash"]
    assert "gemini-2.5-flash-preview-tts" not in posts
    assert "gemini-embedding-001" not in posts
    if status in (404, 410):
        assert "gemini-3.5-flash-lite" in router.dead_models["gemini"]



def test_edge_tts_empty_full_stream_still_tries_sentence_chunks_before_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class EmptyWholeNarrationCommunicate:
        def __init__(self, text, voice, **kwargs):
            self.text = text

        async def stream(self):
            if "First sentence" in self.text and "Second sentence" in self.text:
                yield {"type": "audio", "data": b""}
            else:
                yield {"type": "audio", "data": b"sentence-mp3:" + self.text.encode("utf-8")}

    class FakeEdgeModule:
        Communicate = EmptyWholeNarrationCommunicate

    durations = {"chunk_000.mp3": 1.5, "chunk_001.mp3": 1.5}
    monkeypatch.setattr(
        DualLanguageVoiceEngine, "_probe_audio_duration",
        staticmethod(lambda path: durations.get(Path(path).name)),
    )
    monkeypatch.setattr(
        "apex.providers.tts.engine.shutil.which",
        lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None,
    )

    def fake_ffmpeg(command, **kwargs):
        Path(command[-1]).write_bytes(b"combined-from-sentence-chunks")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("apex.providers.tts.engine.subprocess.run", fake_ffmpeg)
    text = "First sentence explains the first point. Second sentence explains the second point."
    audio, words = DualLanguageVoiceEngine(
        edge_tts_module=FakeEdgeModule()
    )._synthesize_edge(text, "en-US-Test", "+0%", "+0Hz")

    assert audio == b"combined-from-sentence-chunks"
    assert words and words[0].start_sec == pytest.approx(0.0)
    assert words[-1].end_sec == pytest.approx(3.0)
    assert all(
        left.end_sec <= right.start_sec + 1e-6
        for left, right in zip(words, words[1:])
    )



def test_stage44_director_coerces_exact_live_malformed_shot_into_strict_shotspec() -> None:
    live_shape = {
        "beat": "Hook",
        "narration": "Every year trillions vanish legally.",
        "duration": 5.0,
        "shot_id": "S001",
        "scene_prompt": (
            "Subject/Action: A towering glass bank vault at dusk acting as a global asset transfer node."
        ),
    }

    class LiveFailureReplayRouter(FakeTournamentRouter):
        def __init__(self):
            super().__init__()
            self.prompts = []

        def generate_text(self, system_prompt, user_prompt, **kwargs):
            self.prompts.append(user_prompt)
            return json.dumps([live_shape]), "gemini"

    router = LiveFailureReplayRouter()
    shots = ScriptTournamentEngine(router).direct_cinema_scenes(
        "Every year trillions vanish legally.", None, config(),
        ResearchDossier(topic="financial flows"), force_custom_cta=True,
    )

    assert len(shots) == 1 and isinstance(shots[0], ShotSpec)
    shot = shots[0]
    assert shot.shot_id == "S001"
    assert shot.act == "Hook" and shot.mood == MoodTag.CLIMAX
    assert shot.start_sec == pytest.approx(0.0) and shot.end_sec == pytest.approx(5.0)
    assert shot.narration_en == "Every year trillions vanish legally."
    assert shot.scene_prompt is not None
    assert len(shot.scene_prompt.subject_and_action) >= 15
    assert len(shot.scene_prompt.environment_and_props) >= 15
    assert len(shot.scene_prompt.camera_lens_and_angle) >= 12
    assert len(shot.scene_prompt.lighting_and_atmosphere) >= 15
    assert len(shot.scene_prompt.depth_layers.foreground) >= 8
    assert len(shot.scene_prompt.depth_layers.midground) >= 8
    assert len(shot.scene_prompt.depth_layers.background) >= 8
    assert len(shot.scene_prompt.color_grade_notes) >= 10
    assert shot.scene_prompt.camera_move.value == "slow_dolly_in"
    for key in (
        '"shot_id"', '"act"', '"mood"', '"engine"', '"fallback_engine"',
        '"start_sec"', '"end_sec"', '"narration_en"', '"narration_hi"',
        '"search_queries"', '"motion_template"', '"motion_data"', '"scene_prompt"',
        '"ambience_bed"', '"sfx_cues"', '"j_cut_lead_sec"', '"depth_layers"',
    ):
        assert key in router.prompts[0]


def test_stage44_director_retries_json_parse_error_with_verbatim_schema_repair() -> None:
    valid = [{
        "act": "Hook", "mood": "hook_intrigue", "engine": "parallax_25d",
        "start_sec": 0, "end_sec": 5,
        "narration_en": "A ledger reveals the mechanism.",
        "scene_prompt": _scene_prompt_dict(),
    }]

    class RepairRouter(FakeTournamentRouter):
        def __init__(self):
            super().__init__()
            self.prompts = []

        def generate_text(self, system_prompt, user_prompt, **kwargs):
            self.prompts.append(user_prompt)
            if len(self.prompts) == 1:
                return "{this is not valid JSON", "gemini"
            return json.dumps(valid), "groq"

    router = RepairRouter()
    shots = ScriptTournamentEngine(router).direct_cinema_scenes(
        "A ledger reveals the mechanism.", None, config(),
        ResearchDossier(topic="ledger"), force_custom_cta=True,
    )
    assert len(router.prompts) == 2
    assert "Previous validation error (verbatim)" in router.prompts[1]
    assert "JSON" in router.prompts[1]
    assert isinstance(shots[0], ShotSpec)


def test_stage44_long_form_direction_chunks_1500_words_and_caps_hero_shots() -> None:
    sentences = []
    for index in range(75):
        sentences.append(" ".join(f"word{index}_{token}" for token in range(20)) + ".")
    script = " ".join(sentences)
    assert len(script.split()) == 1500
    cfg = config().model_copy(update={
        "target_duration_minutes": 10.5,
        "shots_per_minute_min": 6,
        "shots_per_minute_max": 8,
        "max_hero_i2v_shots": 2,
    })

    class ChunkedDirectorRouter(FakeTournamentRouter):
        def __init__(self):
            super().__init__()
            self.prompts = []
            self.kwargs_seen = []

        def generate_text(self, system_prompt, user_prompt, **kwargs):
            self.prompts.append(user_prompt)
            self.kwargs_seen.append(kwargs)
            match = re.search(r"Desired shots in this chunk: (\d+)", user_prompt)
            assert match is not None
            desired = int(match.group(1))
            generated = []
            for index in range(desired):
                generated.append({
                    "shot_id": "S999",
                    "act": "Hook" if index == 0 else "Investigation",
                    "mood": "hook_intrigue" if index == 0 else "investigation",
                    "engine": "hero_i2v",
                    "start_sec": 0.0,
                    "end_sec": 5.0,
                    "narration_en": f"The documentary examines evidence beat {len(self.prompts)} {index}.",
                    "scene_prompt": _scene_prompt_dict(),
                })
            return json.dumps(generated), "gemini"

    router = ChunkedDirectorRouter()
    shots = ScriptTournamentEngine(router).direct_cinema_scenes(
        script, None, cfg, ResearchDossier(topic="long documentary"),
    )

    assert len(router.prompts) >= 5
    assert all("Exact JSON schema example" in prompt for prompt in router.prompts)
    assert all(kwargs.get("max_tokens", 0) > 1000 for kwargs in router.kwargs_seen)
    assert [shot.shot_id for shot in shots] == [f"S{index:03d}" for index in range(1, len(shots) + 1)]
    assert all(left.end_sec <= right.start_sec for left, right in zip(shots, shots[1:]))
    assert sum(shot.engine == EngineType.HERO_I2V for shot in shots) <= cfg.max_hero_i2v_shots
    assert shots[-1].engine == EngineType.REUSABLE_ASSET
    assert shots[-1].reusable_asset_key == "cta_outro"


def test_stage44_router_skips_groq_otpm_retry_and_fails_over_immediately() -> None:
    calls = []
    sleeps = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "api.groq.com":
            return httpx.Response(
                429,
                json={"error": {
                    "message": "Request too large for model qwen/qwen3.8-27b on output tokens per minute (OTPM): Limit 1000, Requested 7000"
                }},
            )
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Recovered with Gemini"}]}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client,
        env={"GROQ_API_KEY": "test-groq", "GEMINI_API_KEY": "test-gemini"},
        min_interval_sec=0,
        sleep=lambda seconds: sleeps.append(seconds),
    )
    try:
        text, provider = router.generate_text(
            "system", "high-output scene direction",
            preferred_providers=["groq", "gemini"],
            max_tokens=7000,
        )
    finally:
        client.close()

    assert text == "Recovered with Gemini" and provider == "gemini"
    assert calls == ["api.groq.com", "generativelanguage.googleapis.com"]
    assert sleeps == []
    high_output_order = router._provider_order(None, max_tokens=7000)
    assert high_output_order == [
        "gemini", "groq", "openrouter", "deepseek", "cloudflare_llm",
        "mistral", "hf_router", "nvidia_nim", "sambanova", "krutrim",
    ]



def test_stage45_json_extraction_unwraps_think_wrappers_and_salvages_truncated_shot_arrays() -> None:
    from apex.core.script_tournament import _extract_shot_list

    first = {"shot_id": "S001", "narration_en": "The first record enters the archive."}
    second = {"shot_id": "S002", "narration": "The second record changes the timeline."}
    wrapped = (
        "<think>Reasoning that must be removed before parsing.</think>" + chr(10)
        + "The response is below." + chr(10)
        + chr(96) * 3 + "json" + chr(10)
        + json.dumps({"shots": [first, second]})
        + chr(10) + chr(96) * 3 + chr(10) + "End of response."
    )
    assert _extract_shot_list(FreeTierLLMRouter.extract_json_payload(wrapped)) == [first, second]
    assert _extract_shot_list({"shotlist": [first, second]}) == [first, second]
    assert _extract_shot_list({"package": {"shots": [first, second]}}) == [first, second]

    truncated = (
        "Director output: ["
        + json.dumps(first)
        + ", "
        + json.dumps(second)
        + ', {"shot_id":"S003","narration_en":"unfinished final shot'
    )
    recovered = FreeTierLLMRouter.extract_json_payload(truncated)
    assert isinstance(recovered, list)
    assert _extract_shot_list(recovered) == [first, second]


def test_stage45_director_rotates_provider_after_parse_failure_and_redacts_preview(capsys) -> None:
    valid_shot = {
        "shot_id": "S001", "act": "Hook", "mood": "hook_intrigue",
        "engine": "parallax_25d", "start_sec": 0, "end_sec": 5,
        "narration_en": "The archive reveals the original record.",
        "scene_prompt": _scene_prompt_dict(),
    }

    class RotatingRouter(FakeTournamentRouter):
        def __init__(self):
            super().__init__()
            self.director_calls = []
            self.last_successful_models = {}

        def generate_text(self, system_prompt, user_prompt, **kwargs):
            self.director_calls.append(kwargs)
            if len(self.director_calls) == 1:
                test_credential = "ghp_" + "secretValueMustNeverAppear123"
                return "Not JSON. Authorization: Bearer " + test_credential, "gemini"
            return json.dumps({"package": {"shots": [valid_shot]}}), "groq"

    router = RotatingRouter()
    shots = ScriptTournamentEngine(router).direct_cinema_scenes(
        "The archive reveals the original record.", None, config(),
        ResearchDossier(topic="archive"), force_custom_cta=True,
    )
    assert len(shots) == 1 and isinstance(shots[0], ShotSpec)
    assert len(router.director_calls) == 2
    assert router.director_calls[0]["expect_json"] is True
    assert router.director_calls[0]["max_tokens"] == 4096
    assert router.director_calls[1]["preferred_providers"][0] == "groq"
    assert "gemini" in router.director_calls[1]["exclude_providers"]
    assert router.director_calls[1]["max_tokens"] == 4096
    output = capsys.readouterr().out
    assert "[APEX Director parse-fail] provider=gemini" in output
    assert "Bearer [REDACTED]" in output
    assert "ghp_secretValueMustNeverAppear123" not in output


def test_stage45_free_provider_secrets_exclude_retired_github_models() -> None:
    specs = {item.name: item for item in secrets_registry.PROVIDER_SPECS}
    assert "github_models" not in specs
    assert specs["cloudflare_llm"].env_vars == ("CF_ACCOUNT_ID", "CF_API_TOKEN")
    assert specs["hf_router"].env_vars == ("HF_TOKEN",)
    github_actions_only = {"GITHUB_TOKEN": "actions-token"}
    retired_alias_only = {"GITHUB_MODELS_TOKEN": "retired-models-token"}
    assert "github_models" not in secrets_registry.get_available_providers("llm", env=github_actions_only)
    assert "github_models" not in secrets_registry.get_available_providers("llm", env=retired_alias_only)
    assert "GITHUB_TOKEN" not in FreeTierLLMRouter.PROVIDERS
    assert "github_models" not in FreeTierLLMRouter.PROVIDER_ORDER
    assert "github_models" not in ScriptTournamentEngine.HIGH_OUTPUT_PROVIDER_ORDER
    env = {
        "CF_ACCOUNT_ID": "test-account",
        "CF_API_TOKEN": "test-cloudflare-token",
        "HF_TOKEN": "test-hf-token",
    }
    available = secrets_registry.get_available_providers("llm", env=env)
    assert all(provider in available for provider in ("cloudflare_llm", "hf_router"))


@pytest.mark.parametrize(
    ("provider", "host", "path", "env", "expected_model", "token"),
    [
        (
            "cloudflare_llm", "api.cloudflare.com",
            "/client/v4/accounts/test-cf-account/ai/v1/chat/completions",
            {"CF_ACCOUNT_ID": "test-cf-account", "CF_API_TOKEN": "cloudflare-test-token"},
            "@cf/meta/llama-3.3-70b-instruct-fp8-fast", "cloudflare-test-token",
        ),
        (
            "hf_router", "router.huggingface.co", "/v1/chat/completions",
            {"HF_TOKEN": "hf-test-token"},
            "Qwen/Qwen2.5-72B-Instruct", "hf-test-token",
        ),
    ],
)
def test_stage45_free_provider_requests_use_exact_openai_compatible_endpoints(
    provider, host, path, env, expected_model, token, tmp_path: Path
) -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.url.host == host and request.url.path == path
        assert request.headers["authorization"] == f"Bearer {token}"
        body = json.loads(request.content)
        assert body["model"] == expected_model
        assert isinstance(body["messages"], list) and body["messages"]
        return httpx.Response(200, json={"choices": [{"message": {"content": "provider response"}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env=env, min_interval_sec=0,
        sleep=lambda _seconds: None, cache_dir=tmp_path / provider,
    )
    try:
        output, selected = router.generate_text(
            "system", "reply", preferred_providers=[provider], max_tokens=64,
        )
    finally:
        client.close()
    assert selected == provider and output == "provider response"
    assert len(seen) == 1


@pytest.mark.parametrize(
    ("provider", "status", "host"),
    [
        ("cloudflare_llm", 401, "api.cloudflare.com"),
        ("cloudflare_llm", 403, "api.cloudflare.com"),
        ("cloudflare_llm", 429, "api.cloudflare.com"),
        ("hf_router", 401, "router.huggingface.co"),
        ("hf_router", 403, "router.huggingface.co"),
        ("hf_router", 429, "router.huggingface.co"),
    ],
)
def test_stage45_free_provider_auth_and_rate_limit_failures_trip_circuit_and_fail_over(
    provider, status, host, tmp_path: Path
) -> None:
    env = {"GROQ_API_KEY": "groq-fallback-token"}
    if provider == "cloudflare_llm":
        env.update({"CF_ACCOUNT_ID": "test-account", "CF_API_TOKEN": "cloudflare-test-token"})
    else:
        env["HF_TOKEN"] = "hf-test-token"

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == host:
            return httpx.Response(status, json={"error": "access unavailable"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "groq fallback"}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env=env, min_interval_sec=0,
        sleep=lambda _seconds: None, cache_dir=tmp_path / f"{provider}-{status}",
    )
    try:
        output, selected = router.generate_text(
            "system", "reply", preferred_providers=[provider, "groq"], max_tokens=32,
        )
    finally:
        client.close()

    assert selected == "groq" and output == "groq fallback"
    assert provider in router.exhausted
    assert host in calls and "api.groq.com" in calls


def test_stage45_gemini_json_mode_falls_back_only_when_model_rejects_mime_field(tmp_path: Path) -> None:
    request_configs = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            config_value = json.loads(request.content)["generationConfig"]
            request_configs.append(dict(config_value))
            if "responseMimeType" in config_value:
                return httpx.Response(400, json={"error": "Unknown field responseMimeType"})
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": json.dumps({"shots": []})}]}}]},
            )
        return httpx.Response(200, json={"models": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeTierLLMRouter(
        client, env={"GEMINI_API_KEY": "test-gemini"},
        min_interval_sec=0, cache_dir=tmp_path,
    )
    try:
        output, provider = router.generate_text(
            "system", "return JSON", preferred_providers=["gemini"],
            expect_json=True, max_tokens=64,
        )
    finally:
        client.close()
    assert provider == "gemini" and json.loads(output) == {"shots": []}
    assert request_configs[0]["responseMimeType"] == "application/json"
    assert "responseMimeType" not in request_configs[1]


def _run_chart_director(motion_data: dict, dossier: ResearchDossier) -> ShotSpec:
    raw_shot = {
        "shot_id": "S001",
        "act": "Evidence",
        "mood": "investigation",
        "engine": "motion_3d",
        "start_sec": 0,
        "end_sec": 5,
        "narration_en": "The cited financial disclosure records the reported figures.",
        "motion_template": "data_chart",
        "motion_data": motion_data,
    }

    class ChartDirectorRouter(FakeTournamentRouter):
        def generate_text(self, system_prompt, user_prompt, **kwargs):
            return json.dumps({"shots": [raw_shot]}), "gemini"

    shots = ScriptTournamentEngine(ChartDirectorRouter()).direct_cinema_scenes(
        "The cited financial disclosure records the reported figures.",
        None,
        config(),
        dossier,
        force_custom_cta=True,
    )
    return shots[0]


def test_director_keeps_data_chart_only_when_every_value_is_in_its_cited_claim() -> None:
    claim = "For fiscal 2024, revenue was 3.4 billion dollars and total assets were 8.2 billion dollars."
    dossier = ResearchDossier(topic="Financial disclosure", verified_facts=[{
        "source_id": "SRC_01",
        "claim": claim,
        "source_name": "Annual report",
        "url": "https://example.test/annual-report",
    }])
    shot = _run_chart_director({
        "source_id": "SRC_01",
        "unit": " billion USD",
        "points": [
            {"label": "Revenue", "value": 3.4},
            {"label": "Total assets", "value": 8.2},
        ],
    }, dossier)

    assert shot.motion_template == "data_chart"
    assert shot.motion_data["source_id"] == "SRC_01"
    assert shot.motion_data["points"] == [
        {"label": "Revenue", "value": 3.4},
        {"label": "Total assets", "value": 8.2},
    ]


def test_director_downgrades_data_chart_to_cited_evidence_when_any_value_is_unverified() -> None:
    claim = "For fiscal 2024, revenue was 3.4 billion dollars and total assets were 8.2 billion dollars."
    dossier = ResearchDossier(topic="Financial disclosure", verified_facts=[{
        "source_id": "SRC_01",
        "claim": claim,
        "source_name": "Annual report",
        "url": "https://example.test/annual-report",
    }])
    shot = _run_chart_director({
        "source_id": "SRC_01",
        "unit": " billion USD",
        "points": [
            {"label": "Revenue", "value": 3.4},
            {"label": "Total assets", "value": 99.0},
        ],
    }, dossier)

    assert shot.motion_template == "evidence_highlight"
    assert shot.motion_data["source_id"] == "SRC_01"
    assert shot.motion_data["quote"] == claim
    assert "not stated" in shot.motion_data["chart_fallback_reason"]
    assert "points" not in shot.motion_data
    from apex.providers.motion_gfx.studio import BroadcastMotionStudio
    rendered = BroadcastMotionStudio().build_html(shot, config().visual_bible)
    assert claim in rendered
    assert 'class="bar-row"' not in rendered


def test_director_downgrades_data_chart_to_title_card_for_unknown_source_id() -> None:
    dossier = ResearchDossier(topic="Financial disclosure", verified_facts=[{
        "source_id": "SRC_01",
        "claim": "Revenue was 3.4 billion dollars and assets were 8.2 billion dollars.",
        "source_name": "Annual report",
        "url": "https://example.test/annual-report",
    }])
    shot = _run_chart_director({
        "source_id": "SRC_UNKNOWN",
        "unit": " billion USD",
        "points": [
            {"label": "Revenue", "value": 3.4},
            {"label": "Assets", "value": 8.2},
        ],
    }, dossier)

    assert shot.motion_template == "title_card"
    assert "points" not in shot.motion_data
    assert "source_id" not in shot.motion_data
    assert "not present" in shot.motion_data["chart_fallback_reason"]
    from apex.providers.motion_gfx.studio import BroadcastMotionStudio
    rendered = BroadcastMotionStudio().build_html(shot, config().visual_bible)
    assert "<h1>Evidence</h1>" in rendered or "Evidence" in rendered
    assert 'class="bar-row"' not in rendered
