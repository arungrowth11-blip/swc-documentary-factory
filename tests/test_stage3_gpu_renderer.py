from __future__ import annotations

import json
import shutil
import sys
import types
import subprocess
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from apex.core.config_loader import load_channel_config
from apex.core.quality_gate import MasterQualityGate
from apex.core.schema import (
    CameraMove, CtaMode, CinemaScenePrompt, DepthLayers, EngineType, LanguageTrack, MasterTimeline,
    MoodTag, ShotSpec, VisualBible, WordTimestamp,
)
from apex.kaggle_worker.checkpoint_store import ShotCheckpointStore
from apex.kaggle_worker.cta_builder import resolve_reusable_cta
from apex.kaggle_worker.flux_local_nf4 import process_pending_stills
from apex.kaggle_worker.hero_i2v_wan import run_hero_i2v
from apex.kaggle_worker.parallax_3d import render_parallax
from apex.kaggle_worker.worker import KaggleCinemaWorker
from apex.providers.renderer.cinema_renderer import CinemaFinishingEngine

REPO_ROOT = Path(__file__).resolve().parents[1]
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="FFmpeg/FFprobe are required by renderer integration tests")


def config():
    return load_channel_config("swc_documentary", repo_root=REPO_ROOT)


def _scene_prompt() -> CinemaScenePrompt:
    return CinemaScenePrompt(
        subject_and_action="A central banker studies an archival ledger beneath a brass desk lamp.",
        environment_and_props="Dark oak boardroom with archival papers and brass lamp reflections.",
        camera_lens_and_angle="Low angle 50mm anamorphic medium frame with deliberate negative space.",
        lighting_and_atmosphere="Warm tungsten rim light against cold slate shadows and soft volumetric haze.",
        depth_layers=DepthLayers(
            foreground="Out-of-focus archival paper edge and brass pen near lens.",
            midground="Sharp banker and open ledger with natural human proportions.",
            background="Tall dark windows overlooking a distant financial district.",
        ),
        color_grade_notes="Deep obsidian blacks, sovereign gold accents, restrained slate steel.",
        camera_move="slow_dolly_in",
    )


def _write_video(path: Path, *, duration: float = 2.0, width: int = 640, height: int = 360,
                 color: str = "0x606060", audio: bool = False, bars: bool = False,
                 silent: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [FFMPEG, "-nostdin", "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={color}:s={width}x{height}:r=24:d={duration:.3f}"]
    if audio:
        source = "anullsrc=r=48000:cl=stereo" if silent else "sine=frequency=440:sample_rate=48000"
        command.extend(["-f", "lavfi", "-i", f"{source}:d={duration:.3f}"])
    video_filter = ""
    if bars:
        video_filter = ",drawbox=x=0:y=0:w=iw:h=ih*0.08:color=black:t=fill,drawbox=x=0:y=ih*0.92:w=iw:h=ih*0.08:color=black:t=fill"
    if video_filter:
        command.extend(["-vf", video_filter.lstrip(",")])
    command.extend(["-t", f"{duration:.3f}", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"])
    if audio:
        command.extend(["-c:a", "aac", "-ac", "2", "-ar", "48000", "-shortest"])
    else:
        command.append("-an")
    command.append(str(path))
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"test video fixture creation failed: {result.stderr[-1000:]}")
    return path


def _write_audio(path: Path, *, duration: float = 3.0, frequency: int = 440) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    source = f"sine=frequency={frequency}:sample_rate=48000:duration={duration}"
    result = subprocess.run([FFMPEG, "-nostdin", "-y", "-loglevel", "error", "-f", "lavfi", "-i", source,
        "-ac", "2", "-ar", "48000", str(path)], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"test audio fixture creation failed: {result.stderr[-1000:]}")
    return path


def _write_still(path: Path, width=640, height=360) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    x = np.linspace(20, 200, width, dtype=np.uint8)[None, :].repeat(height, axis=0)
    y = np.linspace(10, 100, height, dtype=np.uint8)[:, None].repeat(width, axis=1)
    pixels = np.stack([x, y, np.full_like(x, 70)], axis=-1)
    Image.fromarray(pixels, "RGB").save(path, format="PNG")
    return path


def test_shot_checkpoint_store_reuses_hash_and_invalidates_only_selected_shot(tmp_path):
    store = ShotCheckpointStore(tmp_path)
    first = tmp_path / "first.mp4"
    second = tmp_path / "second.mp4"
    first.write_bytes(b"first-rendered-video-bytes")
    second.write_bytes(b"second-rendered-video-bytes")
    store.mark_shot_done("S001", first, {
        "engine_used": "stock_semantic", "fallback_used": False, "duration_sec": 3.5, "input_hash": "hash-one",
    })
    store.mark_shot_done("S002", second, {
        "engine_used": "parallax_25d", "fallback_used": False, "duration_sec": 4.0, "input_hash": "hash-two",
    })
    assert store.is_shot_done("S001", "hash-one")
    assert not store.is_shot_done("S001", "changed-input")
    assert store.get_resume_summary(["S001", "S002"], {"S001": "hash-one", "S002": "hash-two"})["completed_count"] == 2
    store.invalidate_shot("S002")
    assert store.is_shot_done("S001", "hash-one")
    assert not store.is_shot_done("S002", "hash-two")
    assert (store.rendered_dir / "S001.mp4").is_file()
    assert not (store.rendered_dir / "S002.mp4").exists()


def test_parallax_cpu_fallback_renders_full_hd_24fps_mp4(tmp_path):
    image = _write_still(tmp_path / "seed.png")
    output = tmp_path / "parallax.mp4"
    report = render_parallax(image, output, 2.0, move=CameraMove.SLOW_DOLLY_IN,
        fps=24, width=1920, height=1080, cpu_test_mode=True)
    assert report["engine"] == "ffmpeg_cinema_motion"
    assert output.is_file() and output.stat().st_size > 1000
    probe = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", str(output)],
        capture_output=True, text=True, check=True).stdout)
    stream = next(item for item in probe["streams"] if item["codec_type"] == "video")
    assert (stream["width"], stream["height"]) == (1920, 1080)
    assert stream["avg_frame_rate"] == "24/1"


def test_hero_i2v_uses_native_wangp_api_with_discovered_lightning_lora(tmp_path, monkeypatch):
    import apex.kaggle_worker.hero_i2v_wan as hero

    wan_root = tmp_path / "Wan2GP"
    (wan_root / "shared").mkdir(parents=True)
    (wan_root / "wgp.py").write_text("# test WanGP installation marker", encoding="utf-8")
    (wan_root / "shared" / "api.py").write_text("# test native API marker", encoding="utf-8")
    image = _write_still(tmp_path / "seed.png")
    output = tmp_path / "hero.mp4"
    captured = {}

    class FakeResult:
        success = True
        errors = []

        def __init__(self, generated):
            self.generated_files = [str(generated)]
            self.artifacts = []

    class FakeJob:
        def __init__(self, generated):
            self.generated = generated

        def result(self, timeout=None):
            captured["timeout"] = timeout
            self.generated.write_bytes(b"wan-generated-video")
            return FakeResult(self.generated)

    class FakeSession:
        def __init__(self, output_dir):
            self.output_dir = Path(output_dir)

        def list_model_defs(self, **kwargs):
            assert kwargs == {"main_output": "video", "inputs": "image"}
            return [{
                "model_type": "wan2.2_14B_i2v", "name": "Wan2.2 14B I2V",
                "metadata": {"capabilities": {"image_to_video": True}},
            }]

        def get_model_availability(self, model_type):
            return {"model_type": model_type, "status": "available"}

        def get_model_schema(self, model_type):
            return {"metadata": {"media_inputs": {"image": {"start": True}}}}

        def get_default_settings(self, model_type):
            return {"model_type": model_type, "prompt": "", "image_start": "",
                "num_inference_steps": 8, "video_length": 81, "force_fps": 16,
                "activated_loras": [], "loras_multipliers": ""}

        def list_loras(self, model_type):
            return {"loras": ["wan2.2_i2v_lightning_4step.safetensors"]}

        def submit_task(self, settings):
            captured["settings"] = dict(settings)
            return FakeJob(self.output_dir / "wan_generated.mp4")

    fake_session = FakeSession(tmp_path)
    shared_module = types.ModuleType("shared")
    shared_module.__path__ = []
    api_module = types.ModuleType("shared.api")
    api_module.init = lambda **kwargs: fake_session
    monkeypatch.setitem(sys.modules, "shared", shared_module)
    monkeypatch.setitem(sys.modules, "shared.api", api_module)
    monkeypatch.setenv("APEX_WAN2GP_DIR", str(wan_root))
    monkeypatch.delenv("APEX_WAN2GP_HEADLESS_COMMAND", raising=False)
    monkeypatch.setattr(hero, "_normalize_video",
        lambda source, destination, fps=24: Path(destination).write_bytes(b"normalized-wan-video"))

    result = run_hero_i2v(image, "A measured documentary camera move.", output, 2.0, fps=24)
    assert result["status"] == "complete"
    assert result["engine"] == "wangp_python_api"
    assert result["lightning_lora"] == "wan2.2_i2v_lightning_4step.safetensors"
    assert captured["timeout"] == 780
    assert captured["settings"]["num_inference_steps"] == 4
    assert captured["settings"]["force_fps"] == 24
    assert captured["settings"]["image_start"] == str(image.resolve())
    assert captured["settings"]["video_length"] == "2.000s"
    assert output.read_bytes() == b"normalized-wan-video"


def test_hero_i2v_timeout_or_missing_headless_bridge_returns_fallback_required(tmp_path, monkeypatch):
    image = _write_still(tmp_path / "hero_seed.png")
    monkeypatch.delenv("APEX_WAN2GP_HEADLESS_COMMAND", raising=False)
    monkeypatch.setenv("APEX_WAN2GP_DIR", str(tmp_path / "missing_wan2gp"))
    result = run_hero_i2v(image, "A restrained documentary camera move.", tmp_path / "hero.mp4", 2.0)
    assert result["status"] == "fallback_required"
    assert "Wan2GP" in result["reason"]

    cfg = config()
    shot = ShotSpec(
        shot_id="S014", act="Hook", mood=MoodTag.HOOK_INTRIGUE, engine=EngineType.HERO_I2V,
        start_sec=0, end_sec=2, narration_en="A powerful historical reveal is about to begin.",
        scene_prompt=_scene_prompt(), asset_path="stills/S014.png",
    )
    bundle = tmp_path / "bundle"
    seed = _write_still(bundle / "stills" / "S014.png")
    worker = object.__new__(KaggleCinemaWorker)
    worker.bundle_dir = bundle
    worker.work_dir = tmp_path / "worker"
    worker.timeline = type("Timeline", (), {"visual_bible": cfg.visual_bible})()
    worker.cpu_test_mode = True
    worker.repo_root = REPO_ROOT
    worker._render_hero_subprocess = lambda _shot, _seed, _destination: {
        "status": "fallback_required", "reason": "simulated CUDA OOM",
    }

    def fake_parallax(_shot, _seed, destination):
        _write_video(destination, duration=2.0, width=640, height=360)
        return {"engine": "ffmpeg_cinema_motion"}

    worker._render_parallax_subprocess = fake_parallax
    raw, engine_used, fallback_used = worker._source_for_shot(shot, tmp_path / "raw")
    assert raw.is_file() and engine_used == "ffmpeg_cinema_motion" and fallback_used is True


def test_cta_builder_reuses_master_builds_once_and_respects_custom_override(tmp_path):
    cfg = config()
    reusable = cfg.reusable_cta.model_copy(update={"master_clip_path": "assets/reusable/cta_master.mp4",
        "mode": CtaMode.REUSE_CACHED, "auto_generate_once_if_missing": True})
    cfg = cfg.model_copy(update={"reusable_cta": reusable})
    bundle = tmp_path / "bundle"
    assets = bundle / "assets" / "reusable"
    assets.mkdir(parents=True)
    cached = _write_video(assets / "cta_master.mp4", duration=1.5, width=640, height=360)
    shot = ShotSpec(
        shot_id="S090", act="CTA", mood=MoodTag.CTA, engine=EngineType.REUSABLE_ASSET,
        start_sec=0, end_sec=1.5, narration_en="Subscribe for the next investigation.",
        reusable_asset_key="cta_outro",
    )
    hit = resolve_reusable_cta(shot, cfg, bundle, tmp_path / "out", tmp_path / "work", cpu_test_mode=True)
    assert hit["cache_hit"] is True and Path(hit["path"]) == cached

    cached.unlink()
    still = _write_still(assets / "cta_outro_master_still.png")
    built = resolve_reusable_cta(shot, cfg, bundle, tmp_path / "out", tmp_path / "work", cpu_test_mode=True)
    master_copy = Path(built["path"])
    assert built["cache_hit"] is False and master_copy.is_file()
    checksum = master_copy.read_bytes()
    reused = resolve_reusable_cta(shot, cfg, bundle, tmp_path / "out", tmp_path / "work", cpu_test_mode=True)
    assert reused["cache_hit"] is True and Path(reused["path"]).read_bytes() == checksum

    custom_shot = shot.model_copy(update={"shot_id": "S091", "force_custom_cta": True, "scene_prompt": _scene_prompt()})
    custom = resolve_reusable_cta(custom_shot, cfg, bundle, tmp_path / "out", tmp_path / "work", cpu_test_mode=True)
    assert custom["engine_used"] == "cta_custom_parallax"
    assert Path(custom["path"]).is_file()
    assert master_copy.read_bytes() == checksum


def test_flux_mock_renderer_only_generates_shots_flagged_for_local_gpu(tmp_path):
    cfg = config()
    requested = ShotSpec(
        shot_id="S041", act="Reveal", mood=MoodTag.REVEAL, engine=EngineType.PARALLAX_25D,
        start_sec=0, end_sec=2, narration_en="The reserve ledger changed everything.",
        scene_prompt=_scene_prompt(), motion_data={"needs_gpu_flux": True},
    )
    already_done = requested.model_copy(update={"shot_id": "S042", "start_sec": 2, "end_sec": 4,
        "motion_data": {"needs_gpu_flux": False}})
    timeline = MasterTimeline(project_id="flux_test", channel_id=cfg.channel_id,
        topic="Local GPU still generation", visual_bible=cfg.visual_bible, shots=[requested, already_done])
    cfg = cfg.model_copy(update={"reusable_cta": cfg.reusable_cta.model_copy(update={"auto_generate_once_if_missing": False})})
    report = process_pending_stills(timeline, tmp_path / "stills", cfg, mock_render=True)
    assert report["completed"] == 1 and report["failed"] == 0
    assert (tmp_path / "stills" / "S041.png").is_file()
    assert not (tmp_path / "stills" / "S042.png").exists()


def test_cinema_finisher_full_bleed_normalizes_landscape_and_portrait_without_black_bars(tmp_path):
    engine = CinemaFinishingEngine()
    cfg = config()
    lut = engine.resolve_lut_file(cfg, [tmp_path], tmp_path / "work")
    source = _write_video(tmp_path / "portrait.mp4", duration=1.5, width=360, height=640, color="0x777777")
    output = engine.normalize_shot_clip(source, tmp_path / "normalized.mp4", 1.5, cfg.visual_bible, lut)
    report = MasterQualityGate()._black_bar_report(output, 1.5)
    assert report["passed"] is True
    probe = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", str(output)],
        capture_output=True, text=True, check=True).stdout)
    video = next(item for item in probe["streams"] if item["codec_type"] == "video")
    assert video["width"] == 1920 and video["height"] == 1080
    assert video["avg_frame_rate"] == "24/1"


def _audio_timeline(tmp_path: Path) -> tuple[MasterTimeline, Any, Path]:
    cfg = config()
    audio_dir = tmp_path / "audio"
    en = _write_audio(audio_dir / "voice_en.wav", duration=2.0, frequency=480)
    hi = _write_audio(audio_dir / "voice_hi.wav", duration=2.0, frequency=520)
    en_track = LanguageTrack(lang_code="en", narration_text="The board records the movement of capital clearly.",
        voice_provider="test_fixture", voice_id="test-en", audio_path=str(en), duration_sec=2.0)
    hi_track = LanguageTrack(lang_code="hi", narration_text="बोर्ड ने पूंजी के प्रवाह का स्पष्ट रिकॉर्ड रखा है।",
        voice_provider="test_fixture", voice_id="test-hi", audio_path=str(hi), duration_sec=2.0)
    stock = ShotSpec(shot_id="S001", act="Act I", mood=MoodTag.INVESTIGATION, engine=EngineType.STOCK_SEMANTIC,
        start_sec=0, end_sec=1, narration_en="The first record establishes a timeline.",
        search_queries=["financial archive footage"])
    climax = ShotSpec(shot_id="S002", act="Act II", mood=MoodTag.CLIMAX, engine=EngineType.STOCK_SEMANTIC,
        start_sec=1, end_sec=2, narration_en="The second record reveals the hidden mechanism.",
        search_queries=["central bank document"], sfx_cues=["whoosh"], j_cut_lead_sec=0.4)
    timeline = MasterTimeline(project_id="audio_test", channel_id=cfg.channel_id, topic="Financial records",
        primary_lang="en", secondary_langs=["hi"], visual_bible=cfg.visual_bible,
        tracks={"en": en_track, "hi": hi_track},
        climax_silence_window={"start_sec": 0.8, "end_sec": 1.0}, shots=[stock, climax])
    return timeline, cfg, audio_dir


def test_four_track_audio_mix_uses_voice_music_ambience_and_real_sfx_fixture(tmp_path):
    timeline, cfg, audio_dir = _audio_timeline(tmp_path)
    assets = tmp_path / "assets"
    music = assets / "music" / "set_a"
    ambience = assets / "ambience"
    sfx = assets / "sfx"
    _write_audio(music / "music_act1.mp3", duration=2.0, frequency=180)
    _write_audio(music / "music_act2.mp3", duration=2.0, frequency=220)
    (ambience / "subtle_room_tone.wav").unlink(missing_ok=True)
    shutil.copy2(REPO_ROOT / "tools" / "sfx-kit" / "sounds" / "whooshes" / "whoosh-fast-medium.wav",
        sfx / "whoosh.wav")
    output = CinemaFinishingEngine().build_4track_audio_mix(
        timeline, "en", cfg, assets, tmp_path / "audio_en_4track.m4a")
    assert output.is_file() and output.stat().st_size > 500
    probe = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", str(output)],
        capture_output=True, text=True, check=True).stdout)
    stream = next(item for item in probe["streams"] if item["codec_type"] == "audio")
    assert stream["channels"] == 2 and stream["sample_rate"] == "48000"


def test_dual_language_assembly_creates_en_hi_masters_preview_and_three_thumbnails(tmp_path):
    timeline, cfg, _audio_dir = _audio_timeline(tmp_path)
    assets = tmp_path / "assets"
    (assets / "music").mkdir(parents=True)
    normalized = []
    finisher = CinemaFinishingEngine()
    for index in range(2):
        source = _write_video(tmp_path / f"source_{index}.mp4", duration=1, color="0x666666")
        normalized.append(finisher.normalize_shot_clip(source, tmp_path / f"clip_{index}.mp4", 1.0,
            timeline.visual_bible))
    masters = finisher.assemble_dual_language_masters(
        timeline, cfg, normalized, tmp_path / "bundle", tmp_path / "out", REPO_ROOT / "assets" / "fonts")
    assert masters["en"].is_file() and masters["hi"].is_file()
    assert (tmp_path / "out" / "audio_hi_4track.m4a").is_file()
    assert masters["preview"].is_file() and masters["preview"].stat().st_size < 15 * 1024 * 1024
    assert all((tmp_path / "out" / "thumbnails" / f"thumb_v{i}.jpg").is_file() for i in (1, 2, 3))


def _make_valid_master(path: Path, *, bars: bool = False, silent: bool = False) -> Path:
    return _write_video(path, duration=2.0, width=1920, height=1080, color="0x666666",
        audio=True, bars=bars, silent=silent)


def test_master_quality_gate_passes_full_bleed_stereo_master(tmp_path):
    cfg = config()
    master = _make_valid_master(tmp_path / "good_master.mp4")
    report = MasterQualityGate().audit_final_master(master, 2.0, cfg.visual_bible)
    assert report["passed"] is True
    assert all(report["checks"].values())
    assert (tmp_path / "master_qc_report.json").is_file()


def test_master_quality_gate_fails_letterboxed_video_and_silent_audio(tmp_path):
    cfg = config()
    letterboxed = _make_valid_master(tmp_path / "letterboxed.mp4", bars=True)
    report = MasterQualityGate().audit_final_master(letterboxed, 2.0, cfg.visual_bible)
    assert report["passed"] is False
    assert report["checks"]["full_bleed_edges"] is False

    silent = _make_valid_master(tmp_path / "silent.mp4", silent=True)
    silent_report = MasterQualityGate().audit_final_master(silent, 2.0, cfg.visual_bible)
    assert silent_report["passed"] is False
    assert silent_report["checks"]["audio_non_silence_and_peak"] is False


def _write_worker_bundle(tmp_path: Path) -> tuple[Path, Path, Path]:
    cfg = config()
    reusable = cfg.reusable_cta.model_copy(update={"master_clip_path": "assets/reusable/cta_master.mp4",
        "mode": CtaMode.REUSE_CACHED, "auto_generate_once_if_missing": True})
    cfg = cfg.model_copy(update={"reusable_cta": reusable})
    bundle = tmp_path / "bundle"
    for folder in ("audio", "stock", "stills", "assets/reusable"):
        (bundle / folder).mkdir(parents=True, exist_ok=True)
    _write_video(bundle / "stock" / "verified_stock.mp4", duration=1, width=640, height=360, color="0x737373")
    _write_still(bundle / "stills" / "S002.png")
    _write_video(bundle / "assets" / "reusable" / "cta_master.mp4", duration=1, width=640, height=360, color="0x555555")
    en_audio = _write_audio(bundle / "audio" / "voice_en.wav", duration=3.0, frequency=440)
    hi_audio = _write_audio(bundle / "audio" / "voice_hi.wav", duration=3.0, frequency=510)
    en_track = LanguageTrack(lang_code="en",
        narration_text="The complete English narration track contains enough words for audio playback.",
        voice_provider="test_fixture", voice_id="en_fixture", audio_path="audio/voice_en.wav", duration_sec=3.0)
    hi_track = LanguageTrack(lang_code="hi",
        narration_text="यह हिंदी वॉयस ट्रैक परीक्षण के लिए पर्याप्त लंबा वाक्य है।",
        voice_provider="test_fixture", voice_id="hi_fixture", audio_path="audio/voice_hi.wav", duration_sec=3.0)
    stock = ShotSpec(shot_id="S001", act="Act I", mood=MoodTag.INVESTIGATION, engine=EngineType.STOCK_SEMANTIC,
        start_sec=0, end_sec=1, narration_en="A verified archival image opens the documentary.",
        search_queries=["central bank archive"], asset_path="stock/verified_stock.mp4")
    parallax = ShotSpec(shot_id="S002", act="Act II", mood=MoodTag.REVEAL, engine=EngineType.PARALLAX_25D,
        start_sec=1, end_sec=2, narration_en="The camera moves through a historical financial document.",
        scene_prompt=_scene_prompt(), asset_path="stills/S002.png")
    cta = ShotSpec(shot_id="S003", act="CTA", mood=MoodTag.CTA, engine=EngineType.REUSABLE_ASSET,
        start_sec=2, end_sec=3, narration_en="Subscribe for the next financial investigation.",
        reusable_asset_key="cta_outro")
    timeline = MasterTimeline(project_id="worker_test", channel_id=cfg.channel_id, topic="Worker end to end",
        primary_lang="en", secondary_langs=["hi"], visual_bible=cfg.visual_bible,
        tracks={"en": en_track, "hi": hi_track}, shots=[stock, parallax, cta])
    (bundle / "master_timeline.json").write_text(timeline.model_dump_json(indent=2), encoding="utf-8")
    (bundle / "channel_config.json").write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
    return bundle, en_audio, hi_audio


def test_worker_cpu_end_to_end_dual_language_and_surgical_fix_shot(tmp_path):
    bundle, _en_audio, _hi_audio = _write_worker_bundle(tmp_path)
    output = tmp_path / "worker_output"
    worker = KaggleCinemaWorker(bundle, output, cpu_test_mode=True, repo_root=REPO_ROOT)
    first = worker.run()
    assert first["status"] == "complete"
    assert Path(first["masters"]["en"]).is_file()
    assert Path(first["masters"]["hi"]).is_file()
    assert Path(first["masters"]["preview"]).is_file()
    store = ShotCheckpointStore(output / "apex_work")
    hashes = {shot.shot_id: __import__("apex.kaggle_worker.worker", fromlist=["_shot_input_hash"])._shot_input_hash(
        shot, bundle) for shot in worker.timeline.shots}
    assert all(store.is_shot_done(shot_id, value) for shot_id, value in hashes.items())

    marker_one = store._paths("S001")[1]
    marker_three = store._paths("S003")[1]
    first_one, first_three = marker_one.read_bytes(), marker_three.read_bytes()
    fixed = KaggleCinemaWorker(bundle, output, cpu_test_mode=True, repo_root=REPO_ROOT).run(fix_shot="S002")
    assert fixed["status"] == "complete"
    assert marker_one.read_bytes() == first_one
    assert marker_three.read_bytes() == first_three
    updated = json.loads(store._paths("S002")[1].read_text(encoding="utf-8"))
    assert updated["engine_used"] == "ffmpeg_cinema_motion"
