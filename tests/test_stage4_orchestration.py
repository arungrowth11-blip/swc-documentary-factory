from __future__ import annotations

import json
import re
import subprocess
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from apex.core import delivery, kaggle_dispatcher
from apex.core.channel_cloner import clone_channel
from apex.core.config_loader import load_channel_config
from apex.core.phase_a_runner import (
    PhaseARunner,
    assert_bundle_secret_free,
    copy_apex_source,
)
from apex.core.schema import (
    CameraMove,
    CinemaScenePrompt,
    DepthLayers,
    EngineType,
    LanguageTrack,
    MasterTimeline,
    MoodTag,
    ShotSpec,
)
from apex.core.topic_manager import mark_topic_used, resolve_topic
from apex.core.timeline_builder import build_audio_first_timeline
from apex.providers.tts.engine import DualLanguageVoiceEngine


REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = [
    ".github/workflows/apex_studio_run.yml",
    ".github/workflows/apex_phase_c_deliver.yml",
    ".github/workflows/apex_publish_youtube.yml",
    ".github/workflows/apex_clone_channel.yml",
]


def _scene() -> CinemaScenePrompt:
    return CinemaScenePrompt(
        subject_and_action="A finance minister reviewing a confidential reserve ledger",
        environment_and_props="A restrained archival office with paper records and a brass desk lamp",
        camera_lens_and_angle="A carefully composed 35mm anamorphic medium shot from a low angle",
        lighting_and_atmosphere="Warm tungsten key light against cool slate shadows and fine haze",
        depth_layers=DepthLayers(
            foreground="An out of focus brass desk lamp near the lower left frame",
            midground="The finance minister and open reserve ledger in sharp focus",
            background="A softly lit archival bookshelf with dark glass windows",
        ),
        color_grade_notes="Deep obsidian shadows, brushed gold accents, restrained film grain",
        camera_move=CameraMove.SLOW_DOLLY_IN,
    )


def _smoke_timeline(config) -> MasterTimeline:
    scene = _scene()
    tracks = {
        "en": LanguageTrack(
            lang_code="en",
            narration_text="The reserve ledger reveals a previously overlooked financial mechanism.",
            voice_provider="test_fixture",
            voice_id="en-test",
            duration_sec=60.0,
        )
    }
    shots = [
        ShotSpec(shot_id="S001", act="Hook", mood=MoodTag.HOOK_INTRIGUE,
            engine=EngineType.STOCK_SEMANTIC, start_sec=0, end_sec=12,
            narration_en="A verified opening archival record establishes the story.",
            search_queries=["finance archive footage"]),
        ShotSpec(shot_id="S002", act="Act I", mood=MoodTag.INVESTIGATION,
            engine=EngineType.MOTION_3D, start_sec=12, end_sec=24,
            narration_en="A title card explains the central financial institution.",
            motion_template="title_card"),
        ShotSpec(shot_id="S003", act="Act II", mood=MoodTag.REVEAL,
            engine=EngineType.PARALLAX_25D, start_sec=24, end_sec=36,
            narration_en="A layered image reveals the historical setting.", scene_prompt=scene),
        ShotSpec(shot_id="S004", act="Climax", mood=MoodTag.CLIMAX,
            engine=EngineType.HERO_I2V, start_sec=36, end_sec=48,
            narration_en="A decisive archival moment changes the interpretation.", scene_prompt=scene),
        ShotSpec(shot_id="S005", act="CTA", mood=MoodTag.CTA,
            engine=EngineType.REUSABLE_ASSET, start_sec=48, end_sec=60,
            narration_en="Subscribe for the next financial investigation.",
            reusable_asset_key="cta_outro"),
    ]
    return MasterTimeline(
        project_id="stage4_smoke",
        channel_id=config.channel_id,
        topic="A Stage Four GPU Smoke Test",
        primary_lang="en",
        secondary_langs=["hi"],
        visual_bible=config.visual_bible,
        tracks=tracks,
        shots=shots,
    )


def test_topic_queue_skips_used_and_mark_is_atomic(tmp_path: Path) -> None:
    channel_dir = tmp_path / "channels" / "sample"
    channel_dir.mkdir(parents=True)
    (channel_dir / "topics_queue.yaml").write_text(
        yaml.safe_dump({"topics": ["First documentary topic", "Second documentary topic"]}),
        encoding="utf-8",
    )
    (channel_dir / "used_topics.json").write_text(
        json.dumps({"version": 1, "used_topics": [{"topic": "First documentary topic"}]}),
        encoding="utf-8",
    )
    topic, is_auto = resolve_topic("AUTO", channel_dir, "global finance")
    assert is_auto is True
    assert topic == "Second documentary topic"

    result = mark_topic_used(channel_dir, topic, "project_002")
    assert result.is_file()
    saved = json.loads(result.read_text(encoding="utf-8"))
    assert saved["used_topics"][-1]["topic"] == topic
    assert saved["used_topics"][-1]["project_id"] == "project_002"
    assert not list(channel_dir.glob("*.tmp"))


def test_topic_queue_exhaustion_uses_free_router_without_repeating(tmp_path: Path) -> None:
    channel_dir = tmp_path / "channel"
    channel_dir.mkdir()
    (channel_dir / "topics_queue.yaml").write_text("topics:\n  - Already used documentary topic\n", encoding="utf-8")
    (channel_dir / "used_topics.json").write_text(
        json.dumps({"used_topics": ["Already used documentary topic"]}), encoding="utf-8"
    )

    class Router:
        def __init__(self):
            self.calls = 0

        def generate_text(self, system_prompt, user_prompt, **kwargs):
            self.calls += 1
            assert "already used documentary topic" in user_prompt.casefold()
            return "A Fresh Global Reserve Investigation", "mock-free-provider"

    router = Router()
    topic, was_auto = resolve_topic("AUTO", channel_dir, "finance", router=router)
    assert was_auto is True
    assert topic == "A Fresh Global Reserve Investigation"
    assert router.calls == 1


def test_smoke_mode_sets_one_minute_and_maps_all_five_engines(tmp_path: Path) -> None:
    runner = PhaseARunner(
        "A Stage Four GPU Smoke Test",
        channel="swc_documentary",
        work_dir=tmp_path / "work",
        repo_root=REPO_ROOT,
        mode="smoke_test_60s",
        env={},
    )
    timeline = runner._apply_smoke_test_timeline(_smoke_timeline(runner.config))
    assert runner.config.target_duration_minutes == 1.0
    assert len(timeline.shots) == 5
    assert [shot.engine for shot in timeline.shots] == [
        EngineType.STOCK_SEMANTIC,
        EngineType.MOTION_3D,
        EngineType.PARALLAX_25D,
        EngineType.HERO_I2V,
        EngineType.REUSABLE_ASSET,
    ]
    assert timeline.shots[-1].end_sec == pytest.approx(60.0)
    assert timeline.climax_silence_window["end_sec"] == pytest.approx(36.0)

    sixth = timeline.shots[0].model_copy(update={
        "shot_id": "S006", "act": "Act III", "start_sec": 60.0, "end_sec": 72.0,
    })
    six_shots = runner._apply_smoke_test_timeline(
        timeline.model_copy(update={"shots": [*timeline.shots, sixth]})
    )
    assert [shot.engine for shot in six_shots.shots] == [
        EngineType.STOCK_SEMANTIC, EngineType.MOTION_3D,
        EngineType.PARALLAX_25D, EngineType.HERO_I2V,
        EngineType.PARALLAX_25D, EngineType.REUSABLE_ASSET,
    ]
    assert six_shots.shots[-1].end_sec == pytest.approx(60.0)


def test_apex_source_is_copied_and_secret_scanner_rejects_injected_credential(tmp_path: Path) -> None:
    real_bundle = tmp_path / "real_bundle"
    real_bundle.mkdir()
    real_source = copy_apex_source(REPO_ROOT, real_bundle)
    assert (real_source / "kaggle_worker" / "worker.py").is_file()
    assert (real_source / "core" / "secrets_registry.py").is_file()
    assert assert_bundle_secret_free(real_bundle) is True

    repo = tmp_path / "repo"
    (repo / "apex" / "core").mkdir(parents=True)
    (repo / "apex" / "tests").mkdir()
    (repo / "apex" / "__init__.py").write_text('"""APEX bundle fixture."""\n', encoding="utf-8")
    (repo / "apex" / "core" / "module.py").write_text(
        "VALUE = 42\\napi_key = self._api_key(provider)\\ntoken = self.env.get('TOKEN')\\n",
        encoding="utf-8",
    )
    (repo / "apex" / "tests" / "test_ignored.py").write_text("raise RuntimeError()\n", encoding="utf-8")
    (repo / "apex" / "core" / "client_secret.json").write_text("{}", encoding="utf-8")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    copied = copy_apex_source(repo, bundle)
    assert (copied / "__init__.py").is_file()
    assert (copied / "core" / "module.py").is_file()
    assert not (copied / "tests").exists()
    assert not (copied / "core" / "client_secret.json").exists()
    assert assert_bundle_secret_free(bundle) is True

    (bundle / "unexpected_api_token.txt").write_text(
        "ghp_abcdefghijklmnopqrstuvwxyz1234567890", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Secret-bearing filename|Secret-like token"):
        assert_bundle_secret_free(bundle)


def test_kaggle_dispatcher_metadata_is_private_secret_free_and_statuses_normalize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "bundle_manifest.json").write_text('{"project_id":"test_project"}\n', encoding="utf-8")
    dataset_meta = kaggle_dispatcher.prepare_kaggle_dataset_metadata(bundle, "creator", "swc_documentary", "test_project")
    dataset = json.loads(dataset_meta.read_text(encoding="utf-8"))
    assert dataset["id"] == "creator/" + kaggle_dispatcher.make_kaggle_slug("apex-b", "swc_documentary", "test_project")
    assert 6 <= len(dataset["title"]) <= 50
    assert dataset["title"].endswith(dataset["id"].rsplit("-", 1)[-1])
    assert dataset["isPrivate"] is True

    long_channel = "swc_documentary_channel_with_a_very_long_name"
    long_slug = kaggle_dispatcher.make_kaggle_slug("apex-b", long_channel, "project_identifier_that_is_also_very_long")
    long_title = kaggle_dispatcher.make_kaggle_dataset_title(long_channel, long_slug)
    assert 6 <= len(long_title) <= 50
    assert long_title.endswith(long_slug.rsplit("-", 1)[-1])
    another_slug = kaggle_dispatcher.make_kaggle_slug("apex-b", long_channel, "different_project_identifier")
    assert kaggle_dispatcher.make_kaggle_dataset_title(long_channel, another_slug) != long_title
    long_kernel_slug = kaggle_dispatcher.make_kaggle_slug("apex-w", long_channel, "project_identifier_that_is_also_very_long")
    long_kernel_title = kaggle_dispatcher.make_kaggle_kernel_title(long_channel, long_kernel_slug)
    assert 6 <= len(long_kernel_title) <= 50
    assert long_kernel_title.endswith(long_kernel_slug.rsplit("-", 1)[-1])
    assert dataset["licenses"] == [{"name": "other"}]
    assert "CC0-1.0" not in json.dumps(dataset)

    kernel_dir = tmp_path / "kernel"
    kernel_meta = kaggle_dispatcher.prepare_kaggle_kernel_metadata(
        kernel_dir, "creator", "swc_documentary", dataset["id"], "test_project"
    )
    kernel = json.loads(kernel_meta.read_text(encoding="utf-8"))
    assert 6 <= len(kernel["title"]) <= 50
    assert kernel["title"].endswith(kernel["id"].rsplit("-", 1)[-1])
    assert kernel["enable_gpu"] is True
    assert kernel["enable_internet"] is True
    assert kernel["is_private"] is True
    assert kernel["dataset_sources"] == [dataset["id"]]
    assert "token" not in json.dumps(dataset).casefold()
    assert "token" not in json.dumps(kernel).casefold()
    assert (kernel_dir / "kaggle_entry.py").is_file()

    statuses = iter([
        subprocess.CompletedProcess([], 0, "Kernel queued", ""),
        subprocess.CompletedProcess([], 0, "Kernel is running", ""),
        subprocess.CompletedProcess([], 0, "Kernel completed", ""),
        subprocess.CompletedProcess([], 1, "Kernel error", "failed"),
        subprocess.CompletedProcess([], 0, "status not available", ""),
    ])
    monkeypatch.setattr(kaggle_dispatcher, "_run", lambda *args, **kwargs: next(statuses))
    assert [kaggle_dispatcher.check_kernel_status("creator/apex-worker") for _ in range(5)] == [
        "queued", "running", "complete", "error", "unknown"
    ]


def test_kaggle_dispatch_versions_or_creates_dataset_then_pushes_kernel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "bundle_manifest.json").write_text('{"project_id":"test_project","channel":"swc_documentary"}\n', encoding="utf-8")
    kernel_dir = tmp_path / "kernel"
    monkeypatch.setenv("KAGGLE_KEY", "runtime-only-test-value")
    monkeypatch.setenv("KAGGLE_USERNAME", "creator")
    calls = []
    kernel_push_attempts = {"count": 0}
    sleeps = []
    monkeypatch.setattr(kaggle_dispatcher.time, "sleep", lambda seconds: sleeps.append(seconds))

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[1:3] == ["datasets", "version"]:
            return subprocess.CompletedProcess(command, 1, "", "dataset does not exist")
        if command[1:3] == ["kernels", "push"]:
            kernel_push_attempts["count"] += 1
            if kernel_push_attempts["count"] < 3:
                return subprocess.CompletedProcess(command, 1, "", "Dataset source is not indexed yet")
        return subprocess.CompletedProcess(command, 0, "success", "")

    monkeypatch.setattr(kaggle_dispatcher, "_run", fake_run)
    dispatched = kaggle_dispatcher.push_bundle_and_launch_kernel(
        bundle, kernel_dir, "creator", "swc_documentary", "test_project"
    )
    assert dispatched["project_id"] == "test_project"
    assert dispatched["channel_id"] == "swc_documentary"
    assert dispatched["dataset_slug"].startswith("creator/apex-b-swc-documentary-")
    assert dispatched["kernel_slug"].startswith("creator/apex-w-swc-documentary-")
    assert 6 <= len(dispatched["dataset_slug"].split("/", 1)[1]) <= 50
    assert 6 <= len(dispatched["kernel_slug"].split("/", 1)[1]) <= 50
    assert [command[1:3] for command in calls] == [
        ["datasets", "version"], ["datasets", "create"],
        ["kernels", "push"], ["kernels", "push"], ["kernels", "push"],
    ]
    assert kernel_push_attempts["count"] == 3
    assert sleeps == [12, 12]
    assert "KAGGLE_KEY" not in (bundle / "dataset-metadata.json").read_text(encoding="utf-8")
    assert "runtime-only-test-value" not in (kernel_dir / "kernel-metadata.json").read_text(encoding="utf-8")


def test_kaggle_output_download_requires_and_returns_valid_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(command, **kwargs):
        destination = Path(command[-1])
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "kaggle_run_summary.json").write_text(
            json.dumps({"project_id": "project_123", "qc_passed": True}), encoding="utf-8"
        )
        return subprocess.CompletedProcess(command, 0, "downloaded", "")

    monkeypatch.setattr(kaggle_dispatcher, "_run", fake_run)
    summary_path = kaggle_dispatcher.download_kernel_outputs("creator/apex-worker", tmp_path / "output")
    assert summary_path.name == "kaggle_run_summary.json"
    assert json.loads(summary_path.read_text(encoding="utf-8"))["project_id"] == "project_123"


def test_telegram_preview_size_guard_and_scorecard_post(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    notifier = delivery.TelegramNotifier({"TELEGRAM_BOT_TOKEN": "123456:mock-token-value",
        "TELEGRAM_CHAT_ID": "42"})
    called = []
    monkeypatch.setattr(delivery.httpx, "post", lambda *args, **kwargs: called.append((args, kwargs))
        or SimpleNamespace(status_code=200, json=lambda: {"ok": True}))
    oversized = tmp_path / "oversized.mp4"
    with oversized.open("wb") as handle:
        handle.truncate(delivery.TELEGRAM_VIDEO_LIMIT_BYTES + 1)
    assert notifier.send_preview_and_scorecard(oversized, {"passed": True}, {}, "https://example.test/release") is False
    assert called == []

    preview = tmp_path / "preview.mp4"
    preview.write_bytes(b"small mocked preview")
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"mock-jpeg")
    qc = {"passed": True, "language_reports": {"en": {
        "checks": {"dimensions": True, "frame_rate": True, "full_bleed_edges": True,
            "audio_non_silence_and_peak": True},
        "metrics": {"width": 1920, "height": 1080, "fps": 24.0, "audio_volume": {"mean_volume_db": -20.0}},
    }}}
    summary = {"gpu_name": "T4", "nvenc_used": True, "fallbacks_used": []}
    assert notifier.send_preview_and_scorecard(preview, qc, summary, "https://example.test/release", thumb) is True
    assert len(called) == 1
    data = called[0][1]["data"]
    assert "Director QC Scorecard" in data["caption"]
    assert "T4" in data["caption"]
    assert "h264" not in data["caption"] or "NVENC" in data["caption"]


def test_youtube_upload_blocks_failed_qc_before_oauth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    video = tmp_path / "master.mp4"
    video.write_bytes(b"video")
    qc = tmp_path / "master_qc_report.json"
    qc.write_text(json.dumps({"passed": False}), encoding="utf-8")
    monkeypatch.setattr(delivery, "_build_youtube_service",
        lambda env: pytest.fail("OAuth must not be initialized before QC passes."))
    with pytest.raises(RuntimeError, match="passed=true"):
        delivery.upload_youtube_private_draft(video, {"title": "Test"}, qc)


def test_youtube_upload_forces_private_even_if_metadata_requests_public(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    video = tmp_path / "master.mp4"
    video.write_bytes(b"video")
    qc = tmp_path / "master_qc_report.json"
    qc.write_text(json.dumps({"passed": True}), encoding="utf-8")
    captured = {}

    class FakeInsert:
        def execute(self):
            return {"id": "video_123"}

    class FakeVideos:
        def insert(self, **kwargs):
            captured.update(kwargs)
            return FakeInsert()

    fake_service = SimpleNamespace(videos=lambda: FakeVideos())
    monkeypatch.setattr(delivery, "_build_youtube_service", lambda env: fake_service)
    monkeypatch.setattr("googleapiclient.http.MediaFileUpload",
        lambda *args, **kwargs: SimpleNamespace(path=args[0]))
    result = delivery.upload_youtube_private_draft(
        video, {"title": "Test", "privacyStatus": "public", "project_id": "project_private_test"}, qc,
        project_id="project_private_test", language="en",
    )
    assert result["privacy_status"] == "private"
    assert captured["body"]["status"]["privacyStatus"] == "private"


def test_channel_cloner_creates_valid_hindi_vertical_channel(tmp_path: Path) -> None:
    (tmp_path / "channels").mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "channels" / "swc_documentary",
        tmp_path / "channels" / "swc_documentary")
    destination = clone_channel(
        "swc_documentary", "swc_hindi_vertical", "SWC Hindi Vertical",
        "Hindi documentary investigations", primary_lang="hi",
        aspect_ratio="9:16", duration_minutes=8.5, repo_root=tmp_path,
    )
    config = load_channel_config("swc_hindi_vertical", repo_root=tmp_path)
    assert destination == tmp_path / "channels" / "swc_hindi_vertical"
    assert config.channel_id == "swc_hindi_vertical"
    assert config.primary_lang == "hi"
    assert config.visual_bible.width == 1080
    assert config.visual_bible.height == 1920
    assert config.target_duration_minutes == 8.5
    assert json.loads((destination / "used_topics.json").read_text(encoding="utf-8"))["used_topics"] == []


@pytest.mark.parametrize("workflow", WORKFLOWS)
def test_stage4_github_workflow_yaml_parses(workflow: str) -> None:
    payload = yaml.safe_load((REPO_ROOT / workflow).read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    assert "jobs" in payload
    assert isinstance(payload["jobs"], dict)


@pytest.mark.parametrize("workflow", WORKFLOWS)
def test_stage4_github_workflow_shell_blocks_parse(workflow: str) -> None:
    payload = yaml.safe_load((REPO_ROOT / workflow).read_text(encoding="utf-8"))
    for job_name, job in payload.get("jobs", {}).items():
        for index, step in enumerate(job.get("steps", [])):
            script = step.get("run")
            if not script:
                continue
            result = subprocess.run(
                ["bash", "-n"], input=script, capture_output=True, text=True, check=False,
            )
            assert result.returncode == 0, (
                f"{workflow} job={job_name} step={index} shell syntax error: {result.stderr}"
            )


def test_project_scoped_kaggle_slugs_are_distinct_and_valid() -> None:
    dataset_one = kaggle_dispatcher.make_kaggle_slug("apex-b", "SWC Documentary", "project-001")
    dataset_two = kaggle_dispatcher.make_kaggle_slug("apex-b", "SWC Documentary", "project-002")
    kernel_one = kaggle_dispatcher.make_kaggle_slug("apex-w", "SWC Documentary", "project-001")
    kernel_two = kaggle_dispatcher.make_kaggle_slug("apex-w", "SWC Documentary", "project-002")
    assert dataset_one != dataset_two
    assert kernel_one != kernel_two
    assert dataset_one != kernel_one
    for slug in (dataset_one, dataset_two, kernel_one, kernel_two):
        assert 6 <= len(slug) <= 50
        assert re.fullmatch(r"[a-z0-9-]+", slug)


def test_package_kaggle_writes_source_and_license_manifest(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "channels").mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "channels" / "swc_documentary", repo / "channels" / "swc_documentary")
    shutil.copytree(REPO_ROOT / "apex", repo / "apex")
    (repo / "assets" / "fonts").mkdir(parents=True)
    (repo / "assets" / "sfx").mkdir(parents=True)
    (repo / "vault" / "music").mkdir(parents=True)
    (repo / "assets" / "fonts" / "Example.ttf").write_bytes(b"font fixture")
    (repo / "assets" / "sfx" / "impact.wav").write_bytes(b"sfx fixture")
    (repo / "vault" / "music" / "bed.mp3").write_bytes(b"music fixture")
    work = tmp_path / "work"
    work.mkdir()
    stock = work / "pixabay.mp4"
    stock.write_bytes(b"stock fixture")
    still = work / "generated.png"
    still.write_bytes(b"generated still fixture")
    runner = PhaseARunner(
        "A licensing manifest fixture", channel="swc_documentary",
        work_dir=work, repo_root=repo, env={},
    )
    timeline = _smoke_timeline(runner.config)
    shots = list(timeline.shots)
    shots[0] = shots[0].model_copy(update={
        "asset_path": str(stock),
        "motion_data": {**shots[0].motion_data, "stock_source": "pixabay"},
    })
    shots[2] = shots[2].model_copy(update={"asset_path": str(still)})
    runner._timeline = timeline.model_copy(update={"shots": shots})
    runner._api_stills_report = {
        "stills": {"S003": str(still)},
        "stills_sources": {"S003": "cloudflare_flux"},
    }
    outputs = runner._package_kaggle()
    bundle = next(path for path in outputs if path.is_dir())
    manifest_path = bundle / "licenses_manifest.json"
    assert manifest_path.is_file()
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets = {item["relative_path"]: item for item in payload["assets"]}
    stock_asset = next(item for item in assets.values() if item["relative_path"].startswith("stock/S001_"))
    assert stock_asset["source_origin"] == "pixabay"
    assert stock_asset["license_classification"] == "pixabay_content_license"
    still_asset = next(item for item in assets.values() if item["relative_path"].startswith("stills/S003_"))
    assert still_asset["source_origin"] == "cloudflare_flux"
    assert still_asset["license_classification"] == "ai_generated"
    assert any(item["relative_path"].endswith("Example.ttf") and item["source_origin"] == "channel_assets"
               for item in assets.values())
    music_asset = next(item for item in assets.values() if item["relative_path"] == "assets/music/bed.mp3")
    assert music_asset["source_origin"] == "local_vault"
    assert music_asset["license_classification"] == "third_party_verify_required"


def test_youtube_upload_resumes_after_thumbnail_failure_without_duplicate_video(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "master.mp4"
    video.write_bytes(b"video")
    thumbnail = tmp_path / "thumb.jpg"
    thumbnail.write_bytes(b"thumbnail")
    subtitle = tmp_path / "hi.srt"
    subtitle.write_text("1\\n00:00:00,000 --> 00:00:01,000\\nNamaste\\n", encoding="utf-8")
    qc = tmp_path / "qc.json"
    qc.write_text(json.dumps({"passed": True}), encoding="utf-8")
    state_path = tmp_path / "youtube_upload_state_hi.json"
    counters = {"video": 0, "thumbnail": 0, "subtitles": 0}
    fail_thumbnail_once = {"value": True}

    class FakeRequest:
        def __init__(self, result=None, fail=False):
            self.result = result or {}
            self.fail = fail
        def execute(self):
            if self.fail:
                raise RuntimeError("simulated thumbnail transport failure")
            return self.result

    class FakeVideos:
        def insert(self, **kwargs):
            counters["video"] += 1
            return FakeRequest({"id": "private_video_42"})

    class FakeThumbnails:
        def set(self, **kwargs):
            counters["thumbnail"] += 1
            if fail_thumbnail_once["value"]:
                fail_thumbnail_once["value"] = False
                return FakeRequest(fail=True)
            return FakeRequest({"status": "ok"})

    class FakeCaptions:
        def insert(self, **kwargs):
            counters["subtitles"] += 1
            return FakeRequest({"id": "caption_1"})

    fake_service = SimpleNamespace(
        videos=lambda: FakeVideos(),
        thumbnails=lambda: FakeThumbnails(),
        captions=lambda: FakeCaptions(),
    )
    monkeypatch.setattr(delivery, "_build_youtube_service", lambda env: fake_service)
    monkeypatch.setattr("googleapiclient.http.MediaFileUpload",
                        lambda *args, **kwargs: SimpleNamespace(path=args[0]))
    arguments = {
        "video_path": video,
        "metadata": {"title": "Test", "project_id": "project_resume_42"},
        "qc_report_path": qc,
        "thumbnail_path": thumbnail,
        "subtitle_paths": {"hi": subtitle},
        "state_path": state_path,
        "project_id": "project_resume_42",
        "language": "hi",
    }
    with pytest.raises(RuntimeError, match="thumbnail transport failure"):
        delivery.upload_youtube_private_draft(**arguments)
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert saved["video_id"] == "private_video_42"
    assert saved["video_uploaded"] is True
    assert saved["thumbnail_uploaded"] is False
    assert counters == {"video": 1, "thumbnail": 1, "subtitles": 0}

    result = delivery.upload_youtube_private_draft(**arguments)
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert result["video_id"] == "private_video_42"
    assert saved["video_uploaded"] is True
    assert saved["thumbnail_uploaded"] is True
    assert saved["subtitles_uploaded"] == ["hi"]
    assert counters == {"video": 1, "thumbnail": 2, "subtitles": 1}


def test_stage4_workflows_support_dynamic_channels_and_release_upload_state() -> None:
    studio = yaml.safe_load((REPO_ROOT / ".github/workflows/apex_studio_run.yml").read_text(encoding="utf-8"))
    studio_on = studio.get("on", studio.get(True, {}))
    assert studio_on["workflow_dispatch"]["inputs"]["channel_id"]["type"] == "string"
    assert "Validate requested channel before installing dependencies" in (
        REPO_ROOT / ".github/workflows/apex_studio_run.yml"
    ).read_text(encoding="utf-8")
    assert studio["permissions"]["models"] == "read"
    steps = studio["jobs"]["phase-a-dispatch"]["steps"]
    probe = next(step for step in steps if step.get("name", "").startswith("Probe configured LLM"))
    phase_a = next(step for step in steps if step.get("name") == "Build and validate Phase A secret-free bundle")
    assert probe["env"]["GITHUB_TOKEN"] == "${{ secrets.GITHUB_TOKEN }}"
    assert phase_a["env"]["GITHUB_TOKEN"] == "${{ secrets.GITHUB_TOKEN }}"

    youtube_text = (REPO_ROOT / ".github/workflows/apex_publish_youtube.yml").read_text(encoding="utf-8")
    assert "if: always()" in youtube_text
    assert "youtube_upload_state_" in youtube_text and ".json" in youtube_text
    assert "gh release upload" in youtube_text and "--clobber" in youtube_text
    phase_c_text = (REPO_ROOT / ".github/workflows/apex_phase_c_deliver.yml").read_text(encoding="utf-8")
    assert "matrix:" in phase_c_text
    assert "delivery_complete.json" in phase_c_text and "delivery_failed.json" in phase_c_text


def test_telegram_html_scorecard_escapes_dynamic_values_and_plain_text_is_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    malicious = '<script>&"bad"'
    summary = {
        "topic": malicious, "project_id": 'project<&"42', "channel_id": "swc<&",
        "gpu_name": "GPU<&", "fallbacks_used": ["S001<&"], "failures": ["failure<&"],
    }
    rendered = delivery.format_html_scorecard(
        {"passed": True}, summary, 'https://example.test/release?x="<tag>"&y=1'
    )
    assert "&lt;script&gt;&amp;&quot;bad&quot;" in rendered
    assert "project&lt;&amp;&quot;42" in rendered
    assert "&lt;tag&gt;" in rendered
    assert "<script>" not in rendered

    notifier = delivery.TelegramNotifier({"TELEGRAM_BOT_TOKEN": "123456:mock-token-value",
        "TELEGRAM_CHAT_ID": "42"})
    calls = []
    monkeypatch.setattr(delivery.httpx, "post", lambda *args, **kwargs: calls.append(kwargs)
        or SimpleNamespace(status_code=200, json=lambda: {"ok": True}))
    assert notifier.send_message(malicious) is True
    assert calls[0]["data"]["text"] == malicious
    assert "parse_mode" not in calls[0]["data"]
    assert notifier.send_message("<b>safe</b>", parse_mode="HTML") is True
    assert calls[1]["data"]["parse_mode"] == "HTML"

    retry_calls = []
    retry_responses = iter([
        SimpleNamespace(status_code=400, json=lambda: {"ok": False, "description": "can't parse entities"}),
        SimpleNamespace(status_code=200, json=lambda: {"ok": True}),
    ])
    monkeypatch.setattr(delivery.httpx, "post", lambda *args, **kwargs: retry_calls.append(kwargs)
        or next(retry_responses))
    assert notifier.send_message("<b>broken</b>", parse_mode="HTML") is True
    assert retry_calls[0]["data"]["parse_mode"] == "HTML"
    assert "parse_mode" not in retry_calls[1]["data"]



def test_edge_tts_sentence_chunk_fallback_drives_audio_first_timeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeZeroBoundaryCommunicate:
        def __init__(self, text, voice, **kwargs):
            self.text = text

        async def stream(self):
            yield {"type": "audio", "data": b"mp3:" + self.text.encode("utf-8")}

    class FakeEdgeModule:
        Communicate = FakeZeroBoundaryCommunicate

    durations = {
        "chunk_000.mp3": 2.0,
        "chunk_001.mp3": 2.0,
        "chunk_002.mp3": 2.0,
        "voice_en.mp3": 6.0,
    }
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
        assert len(manifest.read_text(encoding="utf-8").splitlines()) == 3
        Path(command[-1]).write_bytes(b"concatenated-edge-tts-mp3")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("apex.providers.tts.engine.subprocess.run", fake_ffmpeg)

    channel_config = load_channel_config("swc_documentary", repo_root=REPO_ROOT)
    narration = (
        "The first sentence establishes the reserve. "
        "The second sentence follows the custody records. "
        "The final sentence confirms the exposure."
    )
    track = DualLanguageVoiceEngine(
        edge_tts_module=FakeEdgeModule()
    ).synthesize_track(narration, "en", channel_config, tmp_path)

    sentence_texts = DualLanguageVoiceEngine._sentence_chunks(track.narration_text)
    assert len(sentence_texts) == 3
    assert len(ffmpeg_calls) == 1
    assert track.duration_sec == pytest.approx(6.0)
    assert track.words[0].start_sec == pytest.approx(0.0)
    assert track.words[-1].end_sec == pytest.approx(6.0)
    assert all(
        left.end_sec <= right.start_sec + 1e-6
        for left, right in zip(track.words, track.words[1:])
    )

    smoke = _smoke_timeline(channel_config)
    shots = [
        smoke.shots[0].model_copy(update={"narration_en": sentence_texts[0]}),
        smoke.shots[1].model_copy(update={"narration_en": sentence_texts[1]}),
        smoke.shots[3].model_copy(update={
            "act": "Climax", "mood": MoodTag.CLIMAX,
            "narration_en": sentence_texts[2],
        }),
    ]
    timeline = build_audio_first_timeline(
        "stage4_edge_sentence_fallback",
        "Edge TTS sentence-chunk timing regression",
        channel_config,
        track,
        {},
        shots,
    )

    assert [shot.start_sec for shot in timeline.shots] == pytest.approx([0.0, 2.0, 4.0])
    assert [shot.end_sec for shot in timeline.shots] == pytest.approx([2.0, 4.0, 6.0])
    assert timeline.climax_silence_window == {"start_sec": 2.0, "end_sec": 4.0}
