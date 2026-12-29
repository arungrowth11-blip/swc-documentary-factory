from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
import numpy as np
import pytest
from PIL import Image

from apex.core.config_loader import load_channel_config
from apex.core.phase_a_runner import PhaseARunner, STAGES, assert_bundle_secret_free
from apex.core.schema import (
    DirectorCheckResult, EngineType, MasterTimeline, MoodTag, ShotSpec, WordTimestamp,
)
from apex.core.vision_qa import VisionDirectorQA
from apex.providers.ai_visual.api_stills import FreeImageAPIRouter
from apex.providers.motion_gfx.studio import BroadcastMotionStudio
from apex.providers.stock.engine import SmartStockEngine
from apex.providers.tts.engine import DualLanguageVoiceEngine

REPO_ROOT = Path(__file__).resolve().parents[1]


def config():
    return load_channel_config("swc_documentary", repo_root=REPO_ROOT)


def good_check():
    return DirectorCheckResult(
        no_watermark_or_logo=True,
        no_deformed_anatomy_or_gibberish_text=True,
        matches_narration_and_mood=True,
        matches_visual_bible_palette=True,
        sharp_and_cinematic_framing=True,
        fix_instruction="",
    )


def bad_check():
    return DirectorCheckResult(
        no_watermark_or_logo=False,
        no_deformed_anatomy_or_gibberish_text=False,
        matches_narration_and_mood=False,
        matches_visual_bible_palette=False,
        sharp_and_cinematic_framing=False,
        fix_instruction="Replace the off-topic frame with a relevant financial archive image.",
    )


def scene_prompt():
    return {
        "subject_and_action": "A central banker studies an archival ledger beneath a brass desk lamp.",
        "environment_and_props": "Dark oak boardroom with archival papers, brass lamp, and glass reflections.",
        "camera_lens_and_angle": "Low angle 50mm anamorphic medium close-up with balanced negative space.",
        "lighting_and_atmosphere": "Warm tungsten rim light against cold slate shadow and restrained haze.",
        "depth_layers": {
            "foreground": "Out-of-focus paper edge and brass pen near the lens.",
            "midground": "Sharp central banker and open archival ledger.",
            "background": "Tall dark windows overlooking a distant financial district.",
        },
        "color_grade_notes": "Deep obsidian blacks, sovereign gold accents, muted slate blue.",
        "camera_move": "slow_dolly_in",
    }


def stock_shot(shot_id: str, query: str = "central bank building exterior") -> ShotSpec:
    return ShotSpec(
        shot_id=shot_id, act="Investigation", mood=MoodTag.INVESTIGATION,
        engine=EngineType.STOCK_SEMANTIC, start_sec=0, end_sec=5,
        narration_en="The central bank building guarded the hidden ledger.",
        search_queries=[query, "financial district architecture", "archival documentary footage"],
    )


class StubVisionQA:
    def __init__(self, passed=True):
        self.passed = passed

    def audit_shots_in_batches(self, shots, media_paths, visual_bible, router, work_dir):
        return {shot.shot_id: (good_check() if self.passed else bad_check()) for shot in shots}


class VisionPassRouter:
    def __init__(self, passed=True):
        self.passed = passed
        self.calls = []

    def audit_image_grid(self, image_bytes, mime_type, shot_descriptions, visual_bible):
        self.calls.append((image_bytes, mime_type, list(shot_descriptions)))
        item = good_check() if self.passed else bad_check()
        return [item for _ in range(4)]


def test_kokoro_sentence_chunk_fallback_without_faster_whisper(tmp_path, monkeypatch):
    class FakeKokoro:
        def create(self, sentence, **kwargs):
            count = 2500 if sentence.startswith("First") else 1500
            return np.ones(count, dtype=np.float32) * 0.02, 1000

    engine = DualLanguageVoiceEngine()
    engine._kokoro_components = lambda: (FakeKokoro(), None)

    def fake_run(args, **kwargs):
        Path(args[-1]).write_bytes(b"mock-mp3-output")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr("apex.providers.tts.engine.shutil.which",
        lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None)
    monkeypatch.setattr("apex.providers.tts.engine.subprocess.run", fake_run)
    track = engine.synthesize_track(
        "First sentence contains several clear words. Second sentence contains another measured group.",
        "en", config(), tmp_path,
    )
    assert track.voice_provider == "kokoro_onnx"
    assert track.duration_sec == pytest.approx(4.0, abs=0.001)
    second = next(word for word in track.words if word.word.casefold() == "second")
    assert second.start_sec == pytest.approx(2.5, abs=0.001)
    assert track.words[-1].end_sec == pytest.approx(4.0, abs=0.001)
    assert all(a.end_sec <= b.start_sec + 1e-6 for a, b in zip(track.words, track.words[1:]))
    assert Path(track.audio_path).read_bytes() == b"mock-mp3-output"


def test_vision_contact_sheet_builds_labeled_2x2_jpeg_and_maps_results(tmp_path):
    qa = VisionDirectorQA()
    items = []
    shots = []
    paths = {}
    for index in range(1, 4):
        path = tmp_path / f"panel_{index}.png"
        Image.new("RGB", (320, 180), (index * 30, index * 20, index * 10)).save(path)
        shot = stock_shot(f"S{index:03d}")
        shot = shot.model_copy(update={"shot_id": f"S{index:03d}"})
        shots.append(shot)
        paths[shot.shot_id] = path
        items.append((shot.shot_id, path))
    sheet = qa.build_contact_sheet_2x2(items, tmp_path / "sheet.jpg", tile_size=(320, 180))
    with Image.open(sheet) as image:
        assert image.format == "JPEG"
        assert image.size == (640, 428)
    router = VisionPassRouter()
    result = qa.audit_shots_in_batches(shots, paths, config().visual_bible, router, tmp_path / "qa")
    assert set(result) == {"S001", "S002", "S003"}
    assert all(value.passed for value in result.values())
    assert len(router.calls) == 1
    assert len(router.calls[0][2]) == 4


def test_vision_qa_returns_advisory_failures_when_provider_unavailable(tmp_path):
    path = tmp_path / "frame.png"
    Image.new("RGB", (64, 64), "black").save(path)
    qa = VisionDirectorQA()

    class DownRouter:
        def audit_image_grid(self, *args, **kwargs):
            raise RuntimeError("all vision providers rate limited")

    result = qa.audit_shots_in_batches(
        [stock_shot("S001")], {"S001": path}, config().visual_bible, DownRouter(), tmp_path / "review")
    assert result["S001"].passed is False
    assert "rate limited" in result["S001"].fix_instruction


def empty_stock_http_client():
    return httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"query": {"pages": {}}})
    ))


def test_smart_stock_prefers_vault_and_prevents_project_clip_reuse(tmp_path):
    vault = tmp_path / "vault" / "pixabay"
    vault.mkdir(parents=True)
    clip = vault / "central_bank_building_exterior.mp4"
    clip.write_bytes(b"local-vault-video-bytes" * 200)
    router = VisionPassRouter(passed=True)
    client = empty_stock_http_client()
    engine = SmartStockEngine(repo_root=tmp_path, http_client=client, env={}, router=router,
        vision_qa=StubVisionQA(passed=True))
    results = engine.resolve_stock_shots(
        [stock_shot("S001"), stock_shot("S002")], config().visual_bible, tmp_path / "run")
    client.close()
    by_id = {shot.shot_id: shot for shot in results}
    assert by_id["S001"].engine == EngineType.STOCK_SEMANTIC
    assert by_id["S001"].asset_path == str(clip)
    assert by_id["S002"].engine == EngineType.PARALLAX_25D
    assert by_id["S002"].scene_prompt is not None
    assert "already assigned" in by_id["S002"].motion_data["stock_fallback_reason"]


def test_smart_stock_upgrades_failed_vision_candidates_to_parallax(tmp_path):
    vault = tmp_path / "vault" / "pexels"
    vault.mkdir(parents=True)
    (vault / "central_bank_archival_hall.mp4").write_bytes(b"clip" * 300)
    client = empty_stock_http_client()
    engine = SmartStockEngine(repo_root=tmp_path, http_client=client, env={}, router=VisionPassRouter(passed=False),
        vision_qa=StubVisionQA(passed=False))
    result = engine.resolve_stock_shots([stock_shot("S011")], config().visual_bible, tmp_path / "run")
    client.close()
    assert result[0].engine == EngineType.PARALLAX_25D
    assert result[0].scene_prompt is not None
    assert "Replace the off-topic" in result[0].motion_data["stock_fallback_reason"]


def test_apify_query_cache_prevents_duplicate_actor_calls(tmp_path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json=[{
            "id": "cached-1", "videoUrl": "https://media.example/stock.mp4",
            "width": 1920, "height": 1080, "description": "central bank"
        }])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    engine = SmartStockEngine(repo_root=tmp_path, http_client=client, env={"APIFY_TOKEN": "test-apify"},
        cache_dir=tmp_path / ".apex_cache")
    first = engine._apify_candidates("central bank archives", config().visual_bible)
    second = engine._apify_candidates("central bank archives", config().visual_bible)
    assert first == second
    assert len(calls) == 1
    assert list((tmp_path / ".apex_cache" / "stock_queries").glob("*.json"))
    client.close()


def test_pixabay_filter_requires_orientation_and_minimum_height():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": [
            {"id": 1, "tags": "correct landscape", "videos": {"large": {"url": "https://media.test/a.mp4", "width": 1920, "height": 1080}}},
            {"id": 2, "tags": "portrait", "videos": {"large": {"url": "https://media.test/b.mp4", "width": 720, "height": 1280}}},
            {"id": 3, "tags": "low res", "videos": {"large": {"url": "https://media.test/c.mp4", "width": 640, "height": 360}}},
        ]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    engine = SmartStockEngine(http_client=client, env={"PIXABAY_API_KEY": "test"})
    results = engine._pixabay_candidates("central bank", config().visual_bible)
    assert [item["id"] for item in results] == ["1"]
    client.close()


def test_free_image_router_fails_over_cloudflare_nvidia_then_huggingface():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "api.cloudflare.com":
            return httpx.Response(429, json={"error": "daily quota exceeded"})
        if request.url.host == "ai.api.nvidia.com":
            return httpx.Response(402, json={"error": "insufficient credits"})
        return httpx.Response(200, content=b"\x89PNG\r\n\x1a\n" + b"x" * 320,
            headers={"content-type": "image/png"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeImageAPIRouter(http_client=client,
        env={"CF_ACCOUNT_ID": "account", "CF_API_TOKEN": "cf", "NVIDIA_API_KEY": "nv", "HF_TOKEN": "hf"})
    data, provider = router._generate_bytes("cinematic prompt", "negative", config().visual_bible)
    assert provider == "hf_inference"
    assert len(data) > 256
    assert router.exhausted == {"cloudflare_flux", "nvidia_flux"}
    assert calls == ["api.cloudflare.com", "ai.api.nvidia.com", "router.huggingface.co"]
    client.close()


def make_timeline_for_image_router() -> MasterTimeline:
    cfg = config()
    shot = ShotSpec(
        shot_id="S021", act="Hook", mood=MoodTag.HOOK_INTRIGUE, engine=EngineType.PARALLAX_25D,
        start_sec=0, end_sec=5, narration_en="The central bank controls the hidden reserve ledger.",
        scene_prompt=scene_prompt(),
    )
    return MasterTimeline(
        project_id="stage2b_test", channel_id=cfg.channel_id, topic="Central bank reserve ledger",
        visual_bible=cfg.visual_bible, shots=[shot],
    )


def test_free_image_api_quota_exhaustion_flags_remaining_flux_for_kaggle(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        status = 429 if request.url.host == "api.cloudflare.com" else 402
        return httpx.Response(status, json={"error": "daily quota exceeded"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    router = FreeImageAPIRouter(http_client=client,
        env={"CF_ACCOUNT_ID": "account", "CF_API_TOKEN": "cf", "NVIDIA_API_KEY": "nv", "HF_TOKEN": "hf"},
        repo_root=REPO_ROOT, vision_router=VisionPassRouter())
    timeline = make_timeline_for_image_router()
    report = router.generate_api_stills(timeline, tmp_path)
    assert report["pending_gpu_flux_shots"] == ["S021"]
    assert timeline.shots[0].motion_data["needs_gpu_flux"] is True
    assert set(report["providers_exhausted"]) == {"cloudflare_flux", "nvidia_flux", "hf_inference"}
    client.close()


def motion_shot(template: str, motion_data: dict) -> ShotSpec:
    return ShotSpec(
        shot_id="S031", act="Evidence", mood=MoodTag.INVESTIGATION, engine=EngineType.MOTION_3D,
        start_sec=0, end_sec=5, narration_en="The verified documents changed the financial picture.",
        motion_template=template, motion_data=motion_data,
    )


@pytest.mark.parametrize("template,motion_data", [
    ("title_card", {"title": "The Hidden Ledger", "subtitle": "A financial investigation"}),
    ("evidence_highlight", {"quote": "The filing recorded the transaction.", "source_id": "SRC_01"}),
    ("data_chart", {"points": [{"label": "Revenue", "value": 120}, {"label": "Profit", "value": 45}],
        "unit": " million", "source_id": "SRC_02"}),
    ("timeline_sequence", {"events": [{"year": "2008", "label": "Fund established"},
        {"year": "2021", "label": "Disclosure published"}]}),
    ("map_callout", {"origin": {"lat": 51.5, "lon": -0.1, "label": "London"},
        "destination": {"lat": 40.7, "lon": -74.0, "label": "New York"}}),
    ("cta_hybrid_overlay", {"title": "Continue the investigation", "subtitle": "Subscribe for the next file"}),
])
def test_broadcast_motion_html_is_self_contained_and_has_frame_api(template, motion_data):
    html = BroadcastMotionStudio().build_html(motion_shot(template, motion_data), config().visual_bible)
    lowered = html.casefold()
    assert "window.__settime" in lowered
    assert "http://" not in lowered and "https://" not in lowered
    assert "<html" in lowered and "</html>" in lowered


def test_data_chart_requires_verified_source_id():
    with pytest.raises(ValueError, match="source_id"):
        BroadcastMotionStudio().build_html(motion_shot("data_chart", {
            "points": [{"label": "Unverified", "value": 17}], "unit": "%"
        }), config().visual_bible)


def test_phase_bundle_secret_validator_refuses_env_and_credential_names(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "master_timeline.json").write_text('{"project_id":"safe"}', encoding="utf-8")
    (bundle / ".env").write_text("GEMINI_API_KEY=do-not-copy", encoding="utf-8")
    with pytest.raises(ValueError, match="filename"):
        assert_bundle_secret_free(bundle)
    (bundle / ".env").unlink()
    (bundle / "client_secret.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="filename"):
        assert_bundle_secret_free(bundle)


def test_phase_bundle_secret_validator_detects_secret_values_in_json(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "config.json").write_text(json.dumps({"GEMINI_API_KEY": "AIza" + "A" * 36}), encoding="utf-8")
    with pytest.raises(ValueError, match="Credential-bearing JSON key|Secret-like token"):
        assert_bundle_secret_free(bundle)


def test_phase_runner_safe_copy_refuses_secret_pattern_source(tmp_path):
    runner = PhaseARunner("Central bank reserve ledger", repo_root=REPO_ROOT, work_dir=tmp_path / "work",
        services={"secret_check": lambda env: None}, min_free_gb=0)
    bundle = runner.work_dir / "kaggle_bundle"
    bundle.mkdir()
    secret = tmp_path / "client_secret.json"
    secret.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Refusing to package"):
        runner._safe_copy(secret, bundle / "assets" / "client_secret.json", bundle)


def test_phase_runner_checkpoint_markers_skip_completed_stages(tmp_path):
    runner = PhaseARunner("Central bank reserve ledger", repo_root=REPO_ROOT, work_dir=tmp_path / "work",
        services={"secret_check": lambda env: None}, min_free_gb=0)

    def stage_factory(stage):
        def execute():
            output = runner.work_dir / f"{stage}.json"
            output.write_text(json.dumps({"stage": stage}), encoding="utf-8")
            return [output]
        return execute

    runner._stage_function = stage_factory
    first = runner.run()
    second = runner.run()
    assert [item["status"] for item in first["stages"]] == ["completed"] * len(STAGES)
    assert [item["status"] for item in second["stages"]] == ["skipped-cache"] * len(STAGES)
    assert all((runner.work_dir / f".apex_stage_{stage}.json").is_file() for stage in STAGES)


def test_phase_runner_dry_run_returns_ordered_stages_without_touching_checkpoints(tmp_path):
    runner = PhaseARunner("Central bank reserve ledger", repo_root=REPO_ROOT, work_dir=tmp_path / "work",
        services={"secret_check": lambda env: None}, min_free_gb=0)
    result = runner.run(from_stage="stock", dry_run=True)
    assert result["stages"] == list(STAGES[STAGES.index("stock"):])
    assert not list(runner.work_dir.glob(".apex_stage_*.json"))
