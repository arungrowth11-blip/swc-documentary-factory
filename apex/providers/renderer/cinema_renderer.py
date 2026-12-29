from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFont

from apex.core.schema import ChannelConfig, EngineType, MasterTimeline


class CinemaFinishingEngine:
    """Single-look broadcast finishing, four-source cinema audio mix, and EN/HI masters."""

    AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg"}

    def __init__(self, *, ffmpeg: Optional[str] = None, ffprobe: Optional[str] = None) -> None:
        self.ffmpeg = ffmpeg or shutil.which("ffmpeg") or ""
        self.ffprobe = ffprobe or shutil.which("ffprobe") or ""
        if not self.ffmpeg:
            raise RuntimeError("CinemaFinishingEngine requires ffmpeg.")
        if not self.ffprobe:
            raise RuntimeError("CinemaFinishingEngine requires ffprobe.")
        self._encoder: Optional[tuple[str, list[str]]] = None

    def _run(self, command: list[str], *, timeout: Optional[int] = None) -> subprocess.CompletedProcess:
        completed = subprocess.run(command, capture_output=True, text=True, check=False, timeout=timeout)
        if completed.returncode != 0:
            raise RuntimeError(
                f"Command failed with exit code {completed.returncode}: {' '.join(command[:8])}\n"
                f"stderr: {completed.stderr[-1600:]}"
            )
        return completed

    def detect_video_encoder(self) -> tuple[str, list[str]]:
        if self._encoder is not None:
            return self._encoder
        encoders = self._run([self.ffmpeg, "-hide_banner", "-encoders"])
        if "h264_nvenc" in encoders.stdout:
            with tempfile.TemporaryDirectory(prefix="apex_nvenc_probe_") as temp_dir:
                probe_file = Path(temp_dir) / "probe.mp4"
                test = subprocess.run(
                    [self.ffmpeg, "-nostdin", "-y", "-loglevel", "error",
                     "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.2",
                     "-frames:v", "2", "-c:v", "h264_nvenc", "-preset", "p5",
                     "-cq", "28", "-b:v", "0", str(probe_file)],
                    capture_output=True, text=True, check=False, timeout=30,
                )
                if test.returncode == 0 and probe_file.is_file() and probe_file.stat().st_size > 0:
                    self._encoder = ("h264_nvenc", ["-preset", "p5", "-cq", "19", "-b:v", "0"])
                    return self._encoder
        self._encoder = ("libx264", ["-preset", "fast", "-crf", "19"])
        return self._encoder

    @staticmethod
    def _validate_cube(path: Path) -> bool:
        if not path.is_file() or path.stat().st_size < 64:
            return False
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        size_found = False
        rows = 0
        for line in content.splitlines():
            value = line.strip()
            if not value or value.startswith("#"):
                continue
            if value.upper().startswith("LUT_3D_SIZE"):
                try:
                    size_found = int(value.split()[-1]) >= 2
                except (ValueError, IndexError):
                    return False
            elif value.upper().startswith(("TITLE", "DOMAIN_MIN", "DOMAIN_MAX")):
                continue
            else:
                parts = value.split()
                if len(parts) == 3:
                    try:
                        tuple(float(item) for item in parts)
                        rows += 1
                    except ValueError:
                        continue
        return size_found and rows >= 8

    def resolve_lut_file(self, config: ChannelConfig, search_roots: list[Path], work_dir: Path) -> Optional[Path]:
        requested = Path(config.visual_bible.lut_file)
        candidates = [requested] if requested.is_absolute() else [Path(root) / requested for root in search_roots]
        source = next((candidate for candidate in candidates if candidate.is_file()), None)
        if source is None:
            return None
        if source.suffix.casefold() == ".cube":
            return source if self._validate_cube(source) else None
        if source.suffix.casefold() != ".zip":
            return None
        cache_root = Path(work_dir) / "lut"
        cache_root.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(source) as archive:
                members = [info for info in archive.infolist()
                    if not info.is_dir() and Path(info.filename).suffix.casefold() == ".cube"]
                if not members:
                    return None
                def rank(info: zipfile.ZipInfo) -> tuple[int, int, str]:
                    name = Path(info.filename).name.casefold()
                    score = sum(term in name for term in ("cinema", "film", "dark", "teal", "kodak", "moody"))
                    return (score, -len(info.filename), info.filename.casefold())
                selected = sorted(members, key=rank, reverse=True)[0]
                data = archive.read(selected)
        except (OSError, zipfile.BadZipFile, KeyError):
            return None
        name = Path(selected.filename).name
        digest_name = f"{source.stat().st_size}_{source.stat().st_mtime_ns}_{name}"
        output = cache_root / digest_name
        if not output.is_file():
            temporary = output.with_suffix(".cube.tmp")
            temporary.write_bytes(data)
            temporary.replace(output)
        return output if self._validate_cube(output) else None

    def normalize_shot_clip(self, src_mp4: Path, dst_mp4: Path, target_duration: float,
                            visual_bible: Any, lut_path: Optional[Path] = None) -> Path:
        source, destination = Path(src_mp4), Path(dst_mp4)
        if not source.is_file() or source.stat().st_size <= 0:
            raise FileNotFoundError(f"Shot source clip is missing or empty: {source}")
        if target_duration <= 0:
            raise ValueError("target_duration must be positive.")
        width, height, fps = int(visual_bible.width), int(visual_bible.height), int(visual_bible.fps)
        if width != 1920 or height != 1080 or fps != 24:
            raise ValueError("APEX broadcast finishing is locked to 1920x1080 at 24 FPS.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        grade = (
            f"lut3d=file='{str(Path(lut_path).resolve()).replace(chr(92), '/')}'"
            if lut_path is not None and self._validate_cube(Path(lut_path))
            else "curves=all='0/0 0.18/0.14 0.72/0.78 1/1',"
                 "colorbalance=rs=0.018:gs=0.006:bs=-0.012:rm=0.008:gm=0.002:bm=-0.006,"
                 "eq=contrast=1.035:saturation=0.94:brightness=-0.006"
        )
        filters = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},fps={fps},setsar=1,{grade},"
            f"vignette=PI/5,noise=alls=2:allf=t+u,"
            f"tpad=stop_mode=clone:stop_duration={target_duration:.3f},trim=duration={target_duration:.3f},"
            "setpts=PTS-STARTPTS,format=yuv420p"
        )
        encoder, args = self.detect_video_encoder()
        temp_output = destination.with_name(destination.stem + ".normalize.tmp.mp4")
        command = [self.ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", str(source),
            "-map", "0:v:0", "-vf", filters, "-an", "-t", f"{target_duration:.3f}",
            "-c:v", encoder, *args, "-r", str(fps), "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(temp_output)]
        try:
            self._run(command, timeout=max(120, int(target_duration * 8)))
            if not temp_output.is_file() or temp_output.stat().st_size <= 0:
                raise RuntimeError("FFmpeg reported success but normalized shot file is empty.")
            temp_output.replace(destination)
        except Exception:
            temp_output.unlink(missing_ok=True)
            raise
        return destination

    @staticmethod
    def _resolve_audio_path(value: Optional[str], assets_dir: Path) -> Optional[Path]:
        if not value:
            return None
        path = Path(value)
        candidates = [path] if path.is_absolute() else [assets_dir.parent / path, assets_dir / path]
        return next((candidate for candidate in candidates if candidate.is_file() and candidate.stat().st_size > 0), None)

    @staticmethod
    def _music_sets(music_dir: Path) -> list[Path]:
        sets = sorted([path for path in music_dir.iterdir() if path.is_dir() and path.name.casefold().startswith("set_")]) if music_dir.exists() else []
        if sets:
            return sets
        return [music_dir] if music_dir.exists() else []

    def _find_music_for_acts(self, timeline: MasterTimeline, music_dir: Path) -> list[tuple[float, float, Path]]:
        acts: list[tuple[str, float, float]] = []
        for shot in timeline.shots:
            existing = next((index for index, item in enumerate(acts) if item[0] == shot.act), None)
            if existing is None:
                acts.append((shot.act, shot.start_sec, shot.end_sec))
            else:
                name, start, end = acts[existing]
                acts[existing] = (name, min(start, shot.start_sec), max(end, shot.end_sec))
        sets = self._music_sets(music_dir)
        selected_set = sets[0] if sets else music_dir
        result: list[tuple[float, float, Path]] = []
        for index, (_act, start, end) in enumerate(acts[:3], start=1):
            flat = [selected_set / f"music_act{index}.mp3", selected_set / f"music_act{index}.wav"]
            chosen = next((candidate for candidate in flat if candidate.is_file()), None)
            if chosen:
                result.append((start, end, chosen))
        return result

    @staticmethod
    def _find_audio_asset(root: Path, key: str) -> Optional[Path]:
        if not root.exists():
            return None
        needles = [key.casefold().replace(" ", "_"), key.casefold().replace("_", " ")]
        candidates = [path for path in root.rglob("*") if path.is_file() and path.suffix.casefold() in CinemaFinishingEngine.AUDIO_EXTENSIONS]
        for path in sorted(candidates):
            name = path.stem.casefold()
            if any(needle and needle in name for needle in needles):
                return path
        return None

    def build_4track_audio_mix(self, timeline: MasterTimeline, lang_code: str, config: ChannelConfig,
                               assets_dir: Path, out_m4a: Path) -> Path:
        language = str(lang_code).lower()
        if language not in timeline.tracks:
            raise ValueError(f"Timeline has no {language!r} language track.")
        voice_track = timeline.tracks[language]
        voice_path = self._resolve_audio_path(voice_track.audio_path, Path(assets_dir))
        if voice_path is None:
            raise FileNotFoundError(f"Voice file for {language!r} is missing: {voice_track.audio_path}")
        total_duration = max((shot.end_sec for shot in timeline.shots), default=0.0)
        if total_duration <= 0:
            raise ValueError("Timeline has no positive video/audio duration.")
        music_dir = Path(assets_dir) / "music"
        sfx_roots = [Path(assets_dir) / "sfx", Path(assets_dir).parent / "tools" / "sfx-kit",
            Path.cwd() / "tools" / "sfx-kit"]
        ambience_root = Path(assets_dir) / "ambience"
        command = [self.ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", str(voice_path)]
        filters: list[str] = []
        voice_label = "voice"
        silence = timeline.climax_silence_window
        voice_filter = (
            "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            "highpass=f=80,equalizer=f=250:width_type=h:width=100:g=-3,"
            "equalizer=f=3000:width_type=h:width=500:g=3,"
            "acompressor=threshold=-18dB:ratio=4:attack=10:release=100"
        )
        if silence:
            start, end = float(silence.get("start_sec", 0)), float(silence.get("end_sec", 0))
            if end > start >= 0:
                voice_filter += f",volume=enable='between(t,{start:.3f},{end:.3f})':volume=0"
        filters.append(f"[0:a]{voice_filter}[{voice_label}]")
        input_index = 1

        music_segments = self._find_music_for_acts(timeline, music_dir)
        music_labels: list[str] = []
        for segment_index, (start, end, path) in enumerate(music_segments):
            transition = 0.4
            segment_start = max(0.0, start - (transition if segment_index > 0 else 0.0))
            segment_end = min(total_duration, end + (transition if segment_index < len(music_segments) - 1 else 0.0))
            duration = max(0.1, segment_end - segment_start)
            delay_ms = max(0, int(round(segment_start * 1000)))
            command.extend(["-stream_loop", "-1", "-i", str(path)])
            fade_in = min(0.8, duration / 3.0)
            fade_out = min(0.8, duration / 3.0)
            filters.append(
                f"[{input_index}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"atrim=duration={duration:.3f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d={fade_in:.3f},afade=t=out:st={max(0.0,duration-fade_out):.3f}:d={fade_out:.3f},"
                f"adelay={delay_ms}|{delay_ms},volume={config.audio_mix.music_volume:.4f}"
                + (f",volume=enable='between(t,{float(silence['start_sec']):.3f},{float(silence['end_sec']):.3f})':volume=0" if silence else "")
                + f"[music{segment_index}]"
            )
            music_labels.append(f"[music{segment_index}]")
            input_index += 1

        if music_labels:
            filters.append("".join(music_labels) + f"amix=inputs={len(music_labels)}:duration=longest:normalize=0[musicmix]")
            filters.append(f"[musicmix][{voice_label}]sidechaincompress=threshold=0.025:ratio={config.audio_mix.ducking_ratio:.3f}:attack=20:release=280[musicduck]")
            music_output = "[musicduck]"
        else:
            music_output = ""

        ambience_labels: list[str] = []
        ambience_files = sorted(path for path in ambience_root.rglob("*")
            if ambience_root.exists() and path.is_file() and path.suffix.casefold() in self.AUDIO_EXTENSIONS)
        if ambience_files:
            for index, shot in enumerate(timeline.shots):
                selected = self._find_audio_asset(ambience_root, shot.ambience_bed) or ambience_files[0]
                delay_ms = max(0, int(round(shot.start_sec * 1000)))
                duration = shot.duration_sec
                command.extend(["-stream_loop", "-1", "-i", str(selected)])
                label = f"amb{index}"
                mute = ""
                if silence:
                    mute = f",volume=enable='between(t,{float(silence['start_sec']):.3f},{float(silence['end_sec']):.3f})':volume=0"
                filters.append(
                    f"[{input_index}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"atrim=duration={duration:.3f},asetpts=PTS-STARTPTS,adelay={delay_ms}|{delay_ms},"
                    f"volume={config.audio_mix.ambience_volume:.4f}{mute}[{label}]"
                )
                ambience_labels.append(f"[{label}]")
                input_index += 1

        sfx_labels: list[str] = []
        for shot in timeline.shots:
            for cue in shot.sfx_cues:
                selected = None
                for root in sfx_roots:
                    selected = self._find_audio_asset(root, cue)
                    if selected:
                        break
                if selected is None:
                    print(f"APEX audio warning: missing real SFX asset for cue {cue!r} in shot {shot.shot_id}; skipping.")
                    continue
                start = max(0.0, shot.start_sec - shot.j_cut_lead_sec)
                delay_ms = int(round(start * 1000))
                command.extend(["-i", str(selected)])
                label = f"sfx{len(sfx_labels)}"
                mute = ""
                if silence:
                    mute = f",volume=enable='between(t,{float(silence['start_sec']):.3f},{float(silence['end_sec']):.3f})':volume=0"
                filters.append(
                    f"[{input_index}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"volume={config.audio_mix.sfx_volume:.4f},adelay={delay_ms}|{delay_ms}{mute}[{label}]"
                )
                sfx_labels.append(f"[{label}]")
                input_index += 1

        mix_labels = [f"[{voice_label}]"]
        if music_output:
            mix_labels.append(music_output)
        mix_labels.extend(ambience_labels)
        mix_labels.extend(sfx_labels)
        mix_inputs = "".join(mix_labels)
        filters.append(
            mix_inputs + f"amix=inputs={len(mix_labels)}:duration=longest:normalize=0,"
            f"alimiter=limit=0.95,loudnorm=I={config.audio_mix.target_lufs:.2f}:TP={config.audio_mix.true_peak_db:.2f}:LRA=11,"
            "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[aout]"
        )
        destination = Path(out_m4a)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.stem + ".tmp.m4a")
        command.extend(["-filter_complex", ";".join(filters), "-map", "[aout]", "-t", f"{total_duration:.3f}",
            "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000", str(temporary)])
        try:
            self._run(command, timeout=max(180, int(total_duration * 5)))
            if not temporary.is_file() or temporary.stat().st_size <= 0:
                raise RuntimeError("FFmpeg audio mix produced an empty file.")
            temporary.replace(destination)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return destination

    def _concat_video_once(self, clips: list[Path], out_video: Path) -> Path:
        if not clips:
            raise ValueError("No normalized shot clips were provided.")
        for clip in clips:
            if not Path(clip).is_file() or Path(clip).stat().st_size <= 0:
                raise FileNotFoundError(f"Normalized shot clip missing or empty: {clip}")
        out_video.parent.mkdir(parents=True, exist_ok=True)
        list_file = out_video.with_suffix(".concat.txt")
        list_file.write_text("".join(f"file '{str(Path(path).resolve()).replace(chr(39), chr(39)+chr(92)+chr(39)+chr(39))}'\n" for path in clips), encoding="utf-8")
        temporary = out_video.with_name(out_video.stem + ".tmp.mp4")
        try:
            self._run([self.ffmpeg, "-nostdin", "-y", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(list_file),
                "-c:v", "copy", "-an", "-movflags", "+faststart", str(temporary)])
            if not temporary.is_file() or temporary.stat().st_size <= 0:
                raise RuntimeError("FFmpeg concat produced an empty video master.")
            temporary.replace(out_video)
        finally:
            list_file.unlink(missing_ok=True)
            temporary.unlink(missing_ok=True)
        return out_video

    def _make_preview(self, master: Path, out_dir: Path) -> Path:
        output = Path(out_dir) / "preview_20s.mp4"
        temporary = output.with_name("preview_20s.tmp.mp4")
        command = [self.ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", str(master),
            "-t", "20", "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,fps=24,setsar=1",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-maxrate", "4200k", "-bufsize", "8400k",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(temporary)]
        self._run(command, timeout=180)
        if not temporary.is_file():
            raise RuntimeError("FFmpeg did not create the Telegram preview.")
        if temporary.stat().st_size >= 15 * 1024 * 1024:
            temporary.unlink(missing_ok=True)
            command[command.index("-crf") + 1] = "31"
            command[command.index("-maxrate") + 1] = "2800k"
            self._run(command, timeout=180)
        if not temporary.is_file() or temporary.stat().st_size >= 15 * 1024 * 1024:
            temporary.unlink(missing_ok=True)
            raise RuntimeError("Could not produce a 20-second Telegram preview smaller than 15 MB.")
        temporary.replace(output)
        return output

    @staticmethod
    def _thumbnail_font(font_dir: Path, size: int) -> ImageFont.ImageFont:
        candidates = [font_dir / "Inter-Variable.ttf", font_dir / "PlayfairDisplay-Variable.ttf"]
        for path in candidates:
            if path.is_file():
                try:
                    return ImageFont.truetype(str(path), size)
                except OSError:
                    continue
        return ImageFont.load_default()

    def _make_thumbnails(self, timeline: MasterTimeline, clips: list[Path], out_dir: Path,
                         fonts_dir: Optional[Path]) -> list[Path]:
        from apex.core.vision_qa import VisionDirectorQA

        output_dir = Path(out_dir) / "thumbnails"
        output_dir.mkdir(parents=True, exist_ok=True)
        font_dir = Path(fonts_dir) if fonts_dir else Path.cwd() / "assets" / "fonts"
        title_font = self._thumbnail_font(font_dir, 56)
        labels = ["THE HIDDEN LEDGER", "THE REVEAL", "FOLLOW THE MONEY"]
        preferred = [shot for shot in timeline.shots if "hook" in shot.act.casefold() or "climax" in shot.act.casefold()]
        chosen = (preferred + timeline.shots)
        candidates: list[tuple[Any, Path]] = []
        for shot in chosen:
            index = next((i for i, item in enumerate(timeline.shots) if item.shot_id == shot.shot_id), None)
            if index is not None and index < len(clips) and all(existing[0].shot_id != shot.shot_id for existing in candidates):
                candidates.append((shot, clips[index]))
            if len(candidates) >= 3:
                break
        while len(candidates) < 3:
            candidates.append(candidates[-1])
        qa = VisionDirectorQA(ffmpeg=self.ffmpeg, ffprobe=self.ffprobe)
        outputs: list[Path] = []
        for index, (shot, clip) in enumerate(candidates[:3], start=1):
            frame = qa.extract_keyframe(clip, output_dir / f"thumb_source_{index}.jpg",
                                        timestamp_sec=max(0.0, shot.duration_sec * 0.55))
            with Image.open(frame) as source:
                image = source.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
            draw = ImageDraw.Draw(image, "RGBA")
            draw.rectangle((0, 570, 1280, 720), fill=(11, 13, 16, 210))
            draw.rectangle((82, 560, 390, 568), fill=(212, 175, 55, 255))
            draw.text((82, 600), labels[index - 1], font=title_font, fill=(248, 244, 231, 255))
            destination = output_dir / f"thumb_v{index}.jpg"
            image.save(destination, quality=93, optimize=True)
            outputs.append(destination)
        return outputs

    def assemble_dual_language_masters(self, timeline: MasterTimeline, config: ChannelConfig,
                                       normalized_clips: list[Path], bundle_dir: Path,
                                       out_dir: Path, fonts_dir: Optional[Path] = None) -> dict[str, Path]:
        output = Path(out_dir)
        output.mkdir(parents=True, exist_ok=True)
        video_only = self._concat_video_once(normalized_clips, output / "video_master.mp4")
        assets_dir = Path(bundle_dir) / "assets"
        masters: dict[str, Path] = {}
        languages = [timeline.primary_lang] + [lang for lang in timeline.secondary_langs if lang != timeline.primary_lang]
        for language in languages:
            audio_path = self.build_4track_audio_mix(timeline, language, config, assets_dir,
                output / f"audio_{language}_4track.m4a")
            master = output / f"APEX_MASTER_{language.upper()}.mp4"
            temporary = master.with_name(master.stem + ".tmp.mp4")
            self._run([self.ffmpeg, "-nostdin", "-y", "-loglevel", "error",
                "-i", str(video_only), "-i", str(audio_path),
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                "-c:a", "copy", "-movflags", "+faststart", str(temporary)])
            if not temporary.is_file() or temporary.stat().st_size <= 0:
                raise RuntimeError(f"Could not mux {language.upper()} master; original video-only render is retained for diagnosis.")
            temporary.replace(master)
            masters[language] = master
        if timeline.primary_lang not in masters:
            raise RuntimeError(f"Primary language {timeline.primary_lang!r} master was not generated.")
        self._make_preview(masters[timeline.primary_lang], output)
        thumbs = self._make_thumbnails(timeline, normalized_clips, output, fonts_dir)
        result = {**masters, "video_master": video_only, "preview": output / "preview_20s.mp4"}
        for index, thumbnail in enumerate(thumbs, start=1):
            result[f"thumbnail_{index}"] = thumbnail
        return result
