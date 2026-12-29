from __future__ import annotations

import json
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
    dataset_meta = kaggle_dispatcher.prepare_kaggle_dataset_metadata(bundle, "creator", "swc_documentary")
    dataset = json.loads(dataset_meta.read_text(encoding="utf-8"))
    assert dataset["id"] == "creator/apex-bundle-swc-documentary"
    assert dataset["isPrivate"] is True

    kernel_dir = tmp_path / "kernel"
    kernel_meta = kaggle_dispatcher.prepare_kaggle_kernel_metadata(
        kernel_dir, "creator", "swc_documentary", dataset["id"]
    )
    kernel = json.loads(kernel_meta.read_text(encoding="utf-8"))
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
    (bundle / "bundle_manifest.json").write_text('{"project_id":"test_project"}\n', encoding="utf-8")
    kernel_dir = tmp_path / "kernel"
    monkeypatch.setenv("KAGGLE_KEY", "runtime-only-test-value")
    monkeypatch.setenv("KAGGLE_USERNAME", "creator")
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[1:3] == ["datasets", "version"]:
            return subprocess.CompletedProcess(command, 1, "", "dataset does not exist")
        return subprocess.CompletedProcess(command, 0, "success", "")

    monkeypatch.setattr(kaggle_dispatcher, "_run", fake_run)
    dispatched = kaggle_dispatcher.push_bundle_and_launch_kernel(
        bundle, kernel_dir, "creator", "swc_documentary"
    )
    assert dispatched["dataset_slug"] == "creator/apex-bundle-swc-documentary"
    assert dispatched["kernel_slug"] == "creator/apex-worker-swc-documentary"
    assert [command[1:3] for command in calls] == [
        ["datasets", "version"], ["datasets", "create"], ["kernels", "push"]
    ]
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
        video, {"title": "Test", "privacyStatus": "public"}, qc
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
