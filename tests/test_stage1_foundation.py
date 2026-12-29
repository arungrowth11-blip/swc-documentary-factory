from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from apex.core.config_loader import load_channel_config
from apex.core.schema import (
    CameraMove,
    CtaMode,
    CinemaScenePrompt,
    DepthLayers,
    DirectorCheckResult,
    EngineType,
    MasterTimeline,
    MoodTag,
    ShotSpec,
)
from apex.core.secrets_registry import (
    assert_minimum_production_secrets,
    preflight_secrets_report,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_swc_channel_yaml_loads_and_validates_dual_language() -> None:
    cfg = load_channel_config("swc_documentary", repo_root=REPO_ROOT)
    assert cfg.channel_id == "swc_documentary"
    assert cfg.primary_lang == "en"
    assert "hi" in cfg.secondary_langs
    assert "en" in cfg.voices and "hi" in cfg.voices
    assert cfg.visual_bible.fps == 24
    assert cfg.visual_bible.width == 1920 and cfg.visual_bible.height == 1080


def test_cinema_scene_prompt_compiles_gpu_ready_prompt() -> None:
    cfg = load_channel_config("swc_documentary", repo_root=REPO_ROOT)
    scene = CinemaScenePrompt(
        subject_and_action="Silhouette of a central banker standing before towering glass windows overlooking rain-soaked financial district at dusk",
        environment_and_props="Minimalist dark oak conference table, brass desk lamp casting warm amber pool, reflection on wet glass",
        camera_lens_and_angle="Low-angle 35mm anamorphic medium-wide shot with subtle architectural leading lines",
        lighting_and_atmosphere="Cold blue city glow outside clashing with warm tungsten interior rim light, fine atmospheric haze",
        depth_layers=DepthLayers(
            foreground="Out-of-focus edge of dark mahogany boardroom chair and crystal water glass",
            midground="Sharp silhouette of executive in tailored charcoal coat facing skyline",
            background="Towering misty skyscrapers with scattered golden office lights at twilight",
        ),
        color_grade_notes="Deep crushed shadows, warm amber highlights, desaturated slate blues",
        camera_move=CameraMove.SLOW_DOLLY_IN,
    )
    compiled = scene.compile_flux_prompt(cfg.visual_bible)
    neg = scene.compile_negative_prompt(cfg.visual_bible)
    assert "Foreground:" in compiled and "Midground focal subject:" in compiled and "Background:" in compiled
    assert "Anamorphic 35mm" in compiled
    assert "watermark" in neg and "deformed hands" in neg


def test_director_binary_qc_blocks_silent_failures() -> None:
    passed = DirectorCheckResult(
        no_watermark_or_logo=True,
        no_deformed_anatomy_or_gibberish_text=True,
        matches_narration_and_mood=True,
        matches_visual_bible_palette=True,
        sharp_and_cinematic_framing=True,
    )
    assert passed.passed is True

    with pytest.raises(ValueError):
        DirectorCheckResult(
            no_watermark_or_logo=False,
            no_deformed_anatomy_or_gibberish_text=True,
            matches_narration_and_mood=True,
            matches_visual_bible_palette=True,
            sharp_and_cinematic_framing=True,
            fix_instruction="",
        )


def test_master_timeline_rejects_overlapping_shots() -> None:
    cfg = load_channel_config("swc_documentary", repo_root=REPO_ROOT)
    scene = CinemaScenePrompt(
        subject_and_action="Container ship cutting through dark North Sea fog at dawn",
        environment_and_props="Stacked steel cargo containers, navigation bridge lights glowing",
        camera_lens_and_angle="Aerial telephoto 85mm compressed perspective tracking shot",
        lighting_and_atmosphere="Overcast cold steel daylight breaking through low maritime fog",
        depth_layers=DepthLayers(
            foreground="Dark churning ocean swells and sea spray near bottom frame",
            midground="Massive cargo vessel hull slicing steadily left to right",
            background="Thick mist horizon obscuring distant port cranes",
        ),
        color_grade_notes="Cold steel teal water with muted rust orange containers",
    )
    s1 = ShotSpec(
        shot_id="S001",
        act="Hook",
        mood=MoodTag.HOOK_INTRIGUE,
        engine=EngineType.PARALLAX_25D,
        start_sec=0.0,
        end_sec=5.0,
        narration_en="Every morning, four hundred billion dollars moves unseen across open water.",
        narration_hi="Har subah, char sau billion dollar bina kisi ki nazar mein aaye samundar paar karta hai.",
        scene_prompt=scene,
    )
    s2_bad = s1.model_copy(update={"shot_id": "S002", "start_sec": 4.0, "end_sec": 9.0})
    with pytest.raises(ValueError):
        MasterTimeline(
            project_id="swc_test_001",
            channel_id="swc_documentary",
            topic="Hidden Maritime Sovereign Corridors",
            visual_bible=cfg.visual_bible,
            shots=[s1, s2_bad],
        )


def test_secrets_registry_maps_all_user_providers() -> None:
    fake_env = {
        "GEMINI_API_KEY": "x",
        "GROQ_API_KEY": "x",
        "SAMBANOVA_API_KEY": "x",
        "DEEPSEEK_API_KEY": "x",
        "OPENROUTER_API_KEY": "x",
        "MISTRAL_API_KEY": "x",
        "CF_ACCOUNT_ID": "x",
        "CF_API_TOKEN": "x",
        "NVIDIA_API_KEY": "x",
        "HF_TOKEN": "x",
        "PIXABAY_API_KEY": "x",
        "COVERR_API_KEY": "x",
        "APIFY_TOKEN": "x",
        "KAGGLE_USERNAME": "u",
        "KAGGLE_KEY": "k",
        "TELEGRAM_BOT_TOKEN": "t",
        "TELEGRAM_CHAT_ID": "c",
    }
    report = preflight_secrets_report(env=fake_env)
    assert "cloudflare_flux" in report["image_api"]
    assert "nvidia_flux" in report["image_api"]
    assert "sambanova" in report["llm"]
    assert "pixabay" in report["stock"]
    assert_minimum_production_secrets(env=fake_env)


def test_anti_placeholder_and_no_windows_hardcoded_paths_in_apex() -> None:
    apex_dir = REPO_ROOT / "apex"
    win_path_re = re.compile(r"[A-Za-z]:\\|\bC:/SWC\b")
    for py_file in apex_dir.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert not win_path_re.search(text), f"Hardcoded Windows path found in {py_file}"
        tree = ast.parse(text, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if len(node.body) == 1 and isinstance(node.body[0], ast.Return):
                    val = node.body[0].value
                    if val is None or (isinstance(val, ast.Constant) and val.value is None):
                        pytest.fail(f"Placeholder `return None` function `{node.name}` found in {py_file}")


def test_reusable_cta_config_and_custom_override() -> None:
    cfg = load_channel_config("swc_documentary", repo_root=REPO_ROOT)
    assert cfg.reusable_cta.mode.value == "reuse_cached"
    assert cfg.reusable_cta.allow_custom_override is True

    reusable_shot = ShotSpec(
        shot_id="S003",
        act="CTA",
        mood=MoodTag.CTA,
        engine=EngineType.REUSABLE_ASSET,
        start_sec=0.0,
        end_sec=4.0,
        narration_en="Subscribe for the next investigation.",
        scene_prompt=None,
        reusable_asset_key="cta_outro",
    )
    assert reusable_shot.scene_prompt is None
    assert reusable_shot.reusable_asset_key == "cta_outro"

    with pytest.raises(ValueError):
        ShotSpec(
            shot_id="S004",
            act="CTA",
            mood=MoodTag.CTA,
            engine=EngineType.REUSABLE_ASSET,
            start_sec=0.0,
            end_sec=4.0,
            narration_en="Subscribe for the next investigation.",
            scene_prompt=None,
            reusable_asset_key=None,
        )
