from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from apex.core.config_loader import load_channel_config
from apex.core.editorial_linter import lint_script, normalize_for_tts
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
