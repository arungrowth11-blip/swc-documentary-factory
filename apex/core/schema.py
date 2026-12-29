from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class EngineType(str, Enum):
    MOTION_3D = "motion_3d"          # Offline HTML/GSAP + 3D WebGL maps/charts/evidence boards
    PARALLAX_25D = "parallax_25d"    # FLUX cinema still + Depth Anything V2 3D camera parallax
    HERO_I2V = "hero_i2v"            # Surgical Image-to-Video (seeded from approved FLUX still)
    STOCK_SEMANTIC = "stock_semantic"  # Vision-verified Pixabay/Coverr/Pexels stock footage
    REUSABLE_ASSET = "reusable_asset"


class CtaMode(str, Enum):
    REUSE_CACHED = "reuse_cached"
    HYBRID_OVERLAY = "hybrid_overlay"
    CUSTOM_PER_VIDEO = "custom_per_video"


class CameraMove(str, Enum):
    SLOW_DOLLY_IN = "slow_dolly_in"
    SLOW_DOLLY_OUT = "slow_dolly_out"
    ORBIT_LEFT = "orbit_left"
    ORBIT_RIGHT = "orbit_right"
    PAN_HORIZONTAL = "pan_horizontal"
    TILT_REVEAL = "tilt_reveal"
    STATIC_LOCKED = "static_locked"


class MoodTag(str, Enum):
    HOOK_INTRIGUE = "hook_intrigue"
    TENSION = "tension"
    INVESTIGATION = "investigation"
    REVEAL = "reveal"
    CLIMAX = "climax"
    REFLECTION = "reflection"
    CTA = "cta"


class DepthLayers(BaseModel):
    """Explicit 3-plane depth structure so Depth Anything V2 produces clean 3D parallax."""
    foreground: str = Field(..., min_length=8, description="Close blurred/framed element near lens")
    midground: str = Field(..., min_length=8, description="Primary focal subject in sharp focus")
    background: str = Field(..., min_length=8, description="Atmospheric setting far behind subject")


class VisualBible(BaseModel):
    """Channel-locked visual identity preventing Frankenstein patchwork look."""
    style_name: str = Field(..., min_length=3)
    aspect_ratio: str = Field(default="16:9", pattern=r"^(16:9|9:16)$")
    width: int = Field(default=1920, ge=720, le=3840)
    height: int = Field(default=1080, ge=720, le=3840)
    fps: int = Field(default=24, ge=24, le=60)
    color_palette: List[str] = Field(..., min_length=3)
    lut_file: str = Field(..., min_length=3)
    lighting_signature: str = Field(..., min_length=15)
    lens_signature: str = Field(..., min_length=15)
    era_and_texture: str = Field(..., min_length=15)
    negative_constraints: List[str] = Field(..., min_length=5)


class CinemaScenePrompt(BaseModel):
    """
    GPU-optimized cinema scene specification written by the AI Scene Director.
    Forces rich lens, lighting, 3-plane depth, and clean composition instead of weak 1-line prompts.
    """
    subject_and_action: str = Field(..., min_length=15)
    environment_and_props: str = Field(..., min_length=15)
    camera_lens_and_angle: str = Field(..., min_length=12)
    lighting_and_atmosphere: str = Field(..., min_length=15)
    depth_layers: DepthLayers
    color_grade_notes: str = Field(..., min_length=10)
    camera_move: CameraMove = CameraMove.SLOW_DOLLY_IN
    motion_description: str = Field(
        default="Subtle cinematic camera push-in, gentle atmospheric dust and light shift, natural physics.",
        min_length=10,
    )
    extra_negative: List[str] = Field(default_factory=list)

    def compile_flux_prompt(self, bible: VisualBible) -> str:
        """Compile a high-precision, GPU-friendly FLUX/RealVisXL prompt locked to the Visual Bible."""
        palette = ", ".join(bible.color_palette)
        return (
            f"{bible.style_name} documentary still frame. "
            f"Subject: {self.subject_and_action}. "
            f"Environment: {self.environment_and_props}. "
            f"Composition depth — Foreground: {self.depth_layers.foreground}; "
            f"Midground focal subject: {self.depth_layers.midground}; "
            f"Background: {self.depth_layers.background}. "
            f"Camera & Lens: {self.camera_lens_and_angle}, {bible.lens_signature}. "
            f"Lighting: {self.lighting_and_atmosphere}, {bible.lighting_signature}. "
            f"Color & Texture: {self.color_grade_notes}, palette ({palette}), {bible.era_and_texture}. "
            f"Photorealistic 35mm cinema frame, ultra-sharp focal plane, zero text, zero watermarks."
        )

    def compile_negative_prompt(self, bible: VisualBible) -> str:
        merged = list(dict.fromkeys(bible.negative_constraints + self.extra_negative))
        return ", ".join(merged)

    def compile_i2v_prompt(self) -> str:
        return (
            f"Cinematic documentary motion, {self.camera_move.value.replace('_', ' ')}. "
            f"{self.motion_description} "
            f"Maintain strict visual consistency, zero morphing, smooth 24fps filmic motion."
        )


class ReusableCtaConfig(BaseModel):
    mode: CtaMode = CtaMode.REUSE_CACHED
    master_clip_path: str = Field(..., min_length=5)
    midroll_stinger_path: Optional[str] = None
    auto_generate_once_if_missing: bool = True
    allow_custom_override: bool = True
    youtube_endscreen_safe_zone: bool = True
    master_prompt: Optional[CinemaScenePrompt] = None


class WordTimestamp(BaseModel):
    word: str
    start_sec: float = Field(..., ge=0.0)
    end_sec: float = Field(..., ge=0.0)

    @model_validator(mode="after")
    def validate_bounds(self) -> "WordTimestamp":
        if self.end_sec < self.start_sec:
            raise ValueError("end_sec cannot be less than start_sec")
        return self


class LanguageTrack(BaseModel):
    lang_code: str = Field(..., pattern=r"^(en|hi)$")
    narration_text: str = Field(..., min_length=20)
    voice_provider: str = Field(..., min_length=2)
    voice_id: str = Field(..., min_length=2)
    audio_path: Optional[str] = None
    subtitle_path: Optional[str] = None
    duration_sec: float = Field(default=0.0, ge=0.0)
    words: List[WordTimestamp] = Field(default_factory=list)


class DirectorCheckResult(BaseModel):
    """Strict binary Head Director QC — zero vague 7/10 scores."""
    no_watermark_or_logo: bool
    no_deformed_anatomy_or_gibberish_text: bool
    matches_narration_and_mood: bool
    matches_visual_bible_palette: bool
    sharp_and_cinematic_framing: bool
    fix_instruction: str = Field(default="")

    @property
    def passed(self) -> bool:
        return all([
            self.no_watermark_or_logo,
            self.no_deformed_anatomy_or_gibberish_text,
            self.matches_narration_and_mood,
            self.matches_visual_bible_palette,
            self.sharp_and_cinematic_framing,
        ])

    @model_validator(mode="after")
    def require_fix_instruction_on_fail(self) -> "DirectorCheckResult":
        if not self.passed and len(self.fix_instruction.strip()) < 10:
            raise ValueError("Failed DirectorCheckResult must include a concrete fix_instruction (>=10 chars)")
        return self


class ShotSpec(BaseModel):
    shot_id: str = Field(..., pattern=r"^S\d{3}$")
    act: str = Field(..., min_length=3)
    mood: MoodTag
    engine: EngineType
    fallback_engine: EngineType = EngineType.PARALLAX_25D
    start_sec: float = Field(..., ge=0.0)
    end_sec: float = Field(..., gt=0.0)
    narration_en: str = Field(..., min_length=5)
    narration_hi: Optional[str] = None
    search_queries: List[str] = Field(default_factory=list)
    scene_prompt: Optional[CinemaScenePrompt] = None
    reusable_asset_key: Optional[str] = None
    force_custom_cta: bool = False
    motion_template: Optional[str] = None
    motion_data: Dict[str, Any] = Field(default_factory=dict)
    ambience_bed: str = Field(default="subtle_room_tone")
    sfx_cues: List[str] = Field(default_factory=list)
    j_cut_lead_sec: float = Field(default=0.0, ge=0.0, le=1.5)
    asset_path: Optional[str] = None
    qc_passed: bool = False
    qc_retries: int = Field(default=0, ge=0, le=2)

    @model_validator(mode="after")
    def validate_shot_timing(self) -> "ShotSpec":
        if self.end_sec <= self.start_sec:
            raise ValueError(f"Shot {self.shot_id}: end_sec must be greater than start_sec")
        if self.engine in {EngineType.PARALLAX_25D, EngineType.HERO_I2V} and self.scene_prompt is None:
            raise ValueError(f"Shot {self.shot_id}: {self.engine.value} requires scene_prompt")
        if self.engine == EngineType.REUSABLE_ASSET and not self.reusable_asset_key and not self.force_custom_cta:
            raise ValueError(f"Shot {self.shot_id}: REUSABLE_ASSET requires reusable_asset_key unless force_custom_cta is true")
        if self.engine == EngineType.STOCK_SEMANTIC and not self.search_queries:
            raise ValueError(f"Shot {self.shot_id}: STOCK_SEMANTIC requires at least 1 search_query")
        if self.engine == EngineType.MOTION_3D and not self.motion_template:
            raise ValueError(f"Shot {self.shot_id}: MOTION_3D requires motion_template")
        return self

    @property
    def duration_sec(self) -> float:
        return round(self.end_sec - self.start_sec, 3)


class MasterTimeline(BaseModel):
    """Single source of truth passed between GitHub Phase A and Kaggle Phase B."""
    schema_version: str = Field(default="1.0")
    project_id: str = Field(..., min_length=4)
    channel_id: str = Field(..., min_length=2)
    topic: str = Field(..., min_length=5)
    primary_lang: str = Field(default="en", pattern=r"^(en|hi)$")
    secondary_langs: List[str] = Field(default_factory=list)
    visual_bible: VisualBible
    tracks: Dict[str, LanguageTrack] = Field(default_factory=dict)
    climax_silence_window: Optional[Dict[str, float]] = None
    shots: List[ShotSpec] = Field(..., min_length=1)

    @field_validator("shots")
    @classmethod
    def validate_shots_integrity(cls, shots: List[ShotSpec]) -> List[ShotSpec]:
        seen = set()
        prev_end = 0.0
        for s in shots:
            if s.shot_id in seen:
                raise ValueError(f"Duplicate shot_id detected: {s.shot_id}")
            seen.add(s.shot_id)
            if s.start_sec < prev_end - 0.05:
                raise ValueError(
                    f"Shot {s.shot_id} overlaps previous shot (start={s.start_sec}, prev_end={prev_end})"
                )
            prev_end = s.end_sec
        return shots


class VoiceLanguageConfig(BaseModel):
    primary_provider: str
    primary_voice: str
    fallback_provider: str = "edge_tts"
    fallback_voice: str
    rate: str = "-3%"
    pitch: str = "-2Hz"


class AudioMixConfig(BaseModel):
    target_lufs: float = -14.0
    true_peak_db: float = -1.5
    music_volume: float = 0.16
    ambience_volume: float = 0.08
    sfx_volume: float = 0.65
    ducking_ratio: float = 4.0


class EngineMixRatios(BaseModel):
    stock_semantic: float = Field(..., ge=0.0, le=1.0)
    parallax_25d: float = Field(..., ge=0.0, le=1.0)
    motion_3d: float = Field(..., ge=0.0, le=1.0)
    hero_i2v: float = Field(..., ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_sum(self) -> "EngineMixRatios":
        total = round(self.stock_semantic + self.parallax_25d + self.motion_3d + self.hero_i2v, 3)
        if not (0.99 <= total <= 1.01):
            raise ValueError(f"EngineMixRatios must sum to 1.0, got {total}")
        return self


class ChannelConfig(BaseModel):
    channel_id: str
    display_name: str
    niche: str
    primary_lang: str = Field(..., pattern=r"^(en|hi)$")
    secondary_langs: List[str] = Field(default_factory=list)
    target_duration_minutes: float = Field(..., gt=0.5, le=30.0)
    shots_per_minute_min: int = Field(..., ge=3, le=20)
    shots_per_minute_max: int = Field(..., ge=4, le=25)
    max_hero_i2v_shots: int = Field(default=5, ge=0, le=10)
    visual_bible: VisualBible
    engine_mix: EngineMixRatios
    voices: Dict[str, VoiceLanguageConfig]
    audio_mix: AudioMixConfig
    reusable_cta: ReusableCtaConfig
    banned_cliches: List[str] = Field(default_factory=list)
    scene_director_rules: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_languages_have_voices(self) -> "ChannelConfig":
        required_langs = [self.primary_lang] + list(self.secondary_langs)
        for lang in required_langs:
            if lang not in self.voices:
                raise ValueError(f"Missing voice config for language '{lang}' in channel '{self.channel_id}'")
        return self
