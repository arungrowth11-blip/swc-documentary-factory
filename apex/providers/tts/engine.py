from __future__ import annotations

import asyncio
import importlib
import inspect
import os
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from pathlib import Path
from typing import Any, Optional

from apex.core.editorial_linter import normalize_for_tts
from apex.core.schema import ChannelConfig, LanguageTrack, WordTimestamp


class DualLanguageVoiceEngine:
    """EN/HI voice synthesis with real provider word boundaries and atomic outputs."""

    def __init__(self, *, edge_tts_module: Any = None, kokoro_factory: Any = None, faster_whisper_model: Any = None) -> None:
        self._edge_tts_module = edge_tts_module
        self._kokoro_factory = kokoro_factory
        self._faster_whisper_model = faster_whisper_model

    @staticmethod
    def _run_async(coroutine: Any) -> Any:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coroutine)
        result: list[Any] = []
        errors: list[BaseException] = []

        def runner() -> None:
            try:
                result.append(asyncio.run(coroutine))
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        thread.join()
        if errors:
            raise errors[0]
        return result[0] if result else None

    def _edge_module(self) -> Any:
        if self._edge_tts_module is not None:
            return self._edge_tts_module
        return importlib.import_module("edge_tts")

    def _kokoro_components(self) -> tuple[Any, Any] | None:
        model_candidates = [Path(os.environ["KOKORO_ONNX_MODEL"])] if os.environ.get("KOKORO_ONNX_MODEL") else [
            Path.cwd() / ".apex_models" / "kokoro-v1.0.onnx",
            Path.cwd() / "models" / "kokoro-v1.0.onnx",
        ]
        voice_candidates = [Path(os.environ["KOKORO_ONNX_VOICES"])] if os.environ.get("KOKORO_ONNX_VOICES") else [
            Path.cwd() / ".apex_models" / "voices-v1.0.bin",
            Path.cwd() / "models" / "voices.bin",
        ]
        model_file = next((path for path in model_candidates if path.is_file()), None)
        voices_file = next((path for path in voice_candidates if path.is_file()), None)
        if model_file is None or voices_file is None:
            return None
        try:
            if self._kokoro_factory is None:
                module = importlib.import_module("kokoro_onnx")
                factory = module.Kokoro
            else:
                factory = self._kokoro_factory
            kokoro = factory(str(model_file), str(voices_file))
            model = self._faster_whisper_model
            if model is None:
                try:
                    whisper_module = importlib.import_module("faster_whisper")
                    model = whisper_module.WhisperModel(
                        os.environ.get("APEX_FASTER_WHISPER_MODEL", "small"),
                        device=os.environ.get("APEX_WHISPER_DEVICE", "cpu"),
                        compute_type=os.environ.get("APEX_WHISPER_COMPUTE_TYPE", "int8"),
                    )
                except (ImportError, OSError, RuntimeError, AttributeError, TypeError):
                    model = None
            return kokoro, model
        except (ImportError, OSError, RuntimeError, AttributeError, TypeError):
            return None

    @staticmethod
    def _word_boundary(event: dict[str, Any]) -> Optional[WordTimestamp]:
        text = str(event.get("text", event.get("word", ""))).strip()
        if not text:
            return None
        try:
            start_ticks = int(event.get("offset", 0))
            duration_ticks = int(event.get("duration", 0))
        except (ValueError, TypeError):
            return None
        start = start_ticks / 10_000_000.0
        end = (start_ticks + duration_ticks) / 10_000_000.0
        if start < 0 or end < start:
            return None
        return WordTimestamp(word=text, start_sec=round(start, 6), end_sec=round(end, 6))

    @staticmethod
    def _sentence_boundary(event: dict[str, Any]) -> Optional[tuple[float, float, str]]:
        text = str(event.get("text", event.get("sentence", ""))).strip()
        try:
            start_ticks = int(event.get("offset", 0))
            duration_ticks = int(event.get("duration", 0))
        except (ValueError, TypeError):
            return None
        start = start_ticks / 10_000_000.0
        end = (start_ticks + duration_ticks) / 10_000_000.0
        if start < 0 or duration_ticks <= 0 or end <= start:
            return None
        return round(start, 6), round(end, 6), text

    @staticmethod
    def _edge_communicate(module: Any, text: str, voice: str, rate: str, pitch: str) -> Any:
        communicate_class = module.Communicate
        kwargs: dict[str, Any] = {"rate": rate, "pitch": pitch}
        try:
            parameters = inspect.signature(communicate_class.__init__).parameters
        except (AttributeError, TypeError, ValueError):
            parameters = {}
        if "boundary" in parameters:
            kwargs["boundary"] = "WordBoundary"
        return communicate_class(text, voice, **kwargs)

    async def _collect_edge_stream(
        self, communicate: Any
    ) -> tuple[bytes, list[WordTimestamp], list[tuple[float, float, str]]]:
        audio = bytearray()
        words: list[WordTimestamp] = []
        sentences: list[tuple[float, float, str]] = []
        async for event in communicate.stream():
            event_type = str(event.get("type", "")).casefold()
            if event_type == "audio":
                chunk = event.get("data", b"")
                if chunk:
                    audio.extend(chunk)
            elif event_type in {"wordboundary", "word_boundary"}:
                stamp = self._word_boundary(event)
                if stamp is not None:
                    words.append(stamp)
            elif event_type in {"sentenceboundary", "sentence_boundary"}:
                sentence = self._sentence_boundary(event)
                if sentence is not None:
                    sentences.append(sentence)
        words.sort(key=lambda word: (word.start_sec, word.end_sec))
        sentences.sort(key=lambda item: (item[0], item[1]))
        return bytes(audio), words, sentences

    def _synthesize_edge_sentence_chunks(
        self, module: Any, text: str, voice: str, rate: str, pitch: str
    ) -> tuple[bytes, list[WordTimestamp]]:
        sentences = self._sentence_chunks(text)
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("edge_tts sentence-chunk fallback requires ffmpeg for MP3 concatenation.")

        with tempfile.TemporaryDirectory(prefix="apex_edge_sentence_chunks_") as temp_dir_name:
            temp_dir = Path(temp_dir_name)
            chunk_files: list[Path] = []
            chunk_durations: list[float] = []
            spoken_sentences: list[str] = []
            for index, sentence in enumerate(sentences):
                communicate = self._edge_communicate(module, sentence, voice, rate, pitch)
                chunk_audio, _chunk_words, _chunk_sentences = self._run_async(
                    self._collect_edge_stream(communicate)
                )
                if not chunk_audio:
                    continue
                chunk_path = temp_dir / f"chunk_{index:03d}.mp3"
                chunk_path.write_bytes(chunk_audio)
                measured_duration = self._probe_audio_duration(chunk_path)
                if measured_duration is None or measured_duration <= 0:
                    raise RuntimeError(
                        f"ffprobe could not measure edge_tts sentence chunk {index + 1}."
                    )
                chunk_files.append(chunk_path)
                chunk_durations.append(float(measured_duration))
                spoken_sentences.append(sentence)

            if not chunk_files:
                raise RuntimeError("edge_tts returned an empty audio stream.")

            concat_manifest = temp_dir / "concat.txt"
            concat_manifest.write_text(
                "".join(f"file '{path.as_posix()}'\n" for path in chunk_files),
                encoding="utf-8",
            )
            combined_path = temp_dir / "combined.mp3"
            completed = subprocess.run(
                [
                    ffmpeg, "-nostdin", "-y", "-loglevel", "error",
                    "-f", "concat", "-safe", "0", "-i", str(concat_manifest),
                    "-c", "copy", str(combined_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if completed.returncode != 0 or not combined_path.is_file():
                detail = (completed.stderr or completed.stdout or "no FFmpeg diagnostic")[-500:]
                raise RuntimeError(f"FFmpeg sentence-chunk concatenation failed: {detail}")
            combined_audio = combined_path.read_bytes()
            if not combined_audio:
                raise RuntimeError("FFmpeg sentence-chunk concatenation produced no audio bytes.")

            timestamps: list[WordTimestamp] = []
            cursor = 0.0
            for sentence, sentence_duration in zip(spoken_sentences, chunk_durations):
                timestamps.extend(self._chunk_word_timestamps(sentence, cursor, sentence_duration))
                cursor += sentence_duration
            if not timestamps:
                raise RuntimeError("edge_tts sentence-chunk fallback produced no word timestamps.")
            return combined_audio, timestamps

    def _synthesize_edge(self, text: str, voice: str, rate: str, pitch: str) -> tuple[bytes, list[WordTimestamp]]:
        module = self._edge_module()
        communicate = self._edge_communicate(module, text, voice, rate, pitch)
        audio, words, sentence_boundaries = self._run_async(self._collect_edge_stream(communicate))
        if not audio:
            raise RuntimeError("edge_tts returned an empty audio stream.")
        if words:
            return audio, words
        if sentence_boundaries:
            narration_sentences = self._sentence_chunks(text)
            sentence_words: list[WordTimestamp] = []
            for index, (start_sec, end_sec, boundary_text) in enumerate(sentence_boundaries):
                sentence_text = boundary_text
                if not sentence_text and index < len(narration_sentences):
                    sentence_text = narration_sentences[index]
                sentence_words.extend(
                    self._chunk_word_timestamps(
                        sentence_text, start_sec, max(0.0, end_sec - start_sec)
                    )
                )
            sentence_words.sort(key=lambda word: (word.start_sec, word.end_sec))
            if sentence_words:
                return audio, sentence_words
        # Some voices emit neither boundary type. Re-synthesize by sentence and use
        # ffprobe-measured MP3 durations as the real timing windows.
        return self._synthesize_edge_sentence_chunks(module, text, voice, rate, pitch)

    @staticmethod
    def _kokoro_synthesize(kokoro: Any, whisper: Any, text: str, voice: str, lang: str, output_mp3: Path) -> tuple[list[WordTimestamp], float]:
        import numpy as np

        samples, sample_rate = kokoro.create(text, voice=voice, speed=1.0, lang=lang)
        sample_array = np.asarray(samples, dtype=np.float32).reshape(-1)
        if sample_array.size == 0 or int(sample_rate) <= 0:
            raise RuntimeError("Kokoro ONNX returned empty audio samples.")
        pcm = (np.clip(sample_array, -1.0, 1.0) * 32767.0).astype(np.int16)
        with tempfile.TemporaryDirectory(prefix="apex_kokoro_") as temp_dir:
            wav_path = Path(temp_dir) / "voice.wav"
            with wave.open(str(wav_path), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(int(sample_rate))
                wav_file.writeframes(pcm.tobytes())
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                raise RuntimeError("Kokoro synthesis requires ffmpeg to encode the studio MP3 output.")
            completed = subprocess.run(
                [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", str(wav_path),
                 "-codec:a", "libmp3lame", "-q:a", "2", "-f", "mp3", str(output_mp3)],
                capture_output=True, text=True, check=False)
            if completed.returncode != 0:
                raise RuntimeError(f"ffmpeg MP3 encoding failed: {completed.stderr[-500:]}")
            segments, _info = whisper.transcribe(str(wav_path), word_timestamps=True, vad_filter=False)
            words: list[WordTimestamp] = []
            for segment in segments:
                for word in getattr(segment, "words", None) or []:
                    token = str(getattr(word, "word", "")).strip()
                    start, end = float(getattr(word, "start", 0.0)), float(getattr(word, "end", 0.0))
                    if token and 0 <= start <= end:
                        words.append(WordTimestamp(word=token, start_sec=round(start, 6), end_sec=round(end, 6)))
            duration = len(sample_array) / float(sample_rate)
            if not words:
                raise RuntimeError("faster-whisper did not return word-level alignment for Kokoro audio.")
            return words, duration

    @staticmethod
    def _sentence_chunks(text: str) -> list[str]:
        chunks = [part.strip() for part in re.split(r"(?<=[.!?।])\s+", text) if part.strip()]
        return chunks or ([text.strip()] if text.strip() else [])

    @staticmethod
    def _chunk_word_timestamps(sentence: str, start_sec: float, duration_sec: float) -> list[WordTimestamp]:
        tokens = re.findall(r"[^\s]+", sentence, flags=re.UNICODE)
        if not tokens:
            return []
        weights = [max(1, len(re.sub(r"[^\w]", "", token, flags=re.UNICODE))) for token in tokens]
        total = float(sum(weights))
        cursor = float(start_sec)
        result: list[WordTimestamp] = []
        for token, weight in zip(tokens, weights):
            word_duration = duration_sec * weight / total
            end = cursor + word_duration
            result.append(WordTimestamp(word=token, start_sec=round(cursor, 6), end_sec=round(end, 6)))
            cursor = end
        if result:
            result[-1] = result[-1].model_copy(update={"end_sec": round(start_sec + duration_sec, 6)})
        return result

    @classmethod
    def _kokoro_synthesize_sentence_chunks(
        cls, kokoro: Any, text: str, voice: str, lang: str, output_mp3: Path
    ) -> tuple[list[WordTimestamp], float]:
        import numpy as np

        chunks = cls._sentence_chunks(text)
        audio_chunks: list[Any] = []
        timestamps: list[WordTimestamp] = []
        offset = 0.0
        sample_rate: Optional[int] = None
        for sentence in chunks:
            samples, rate = kokoro.create(sentence, voice=voice, speed=1.0, lang=lang)
            rate = int(rate)
            array = np.asarray(samples, dtype=np.float32).reshape(-1)
            if array.size == 0 or rate <= 0:
                raise RuntimeError("Kokoro returned an empty sentence audio chunk.")
            if sample_rate is None:
                sample_rate = rate
            elif sample_rate != rate:
                raise RuntimeError("Kokoro changed sample rate between sentence chunks.")
            chunk_duration = len(array) / float(rate)
            if chunk_duration <= 0:
                raise RuntimeError("Kokoro sentence chunk has invalid measured duration.")
            timestamps.extend(cls._chunk_word_timestamps(sentence, offset, chunk_duration))
            audio_chunks.append(array)
            offset += chunk_duration
        if sample_rate is None or not audio_chunks:
            raise RuntimeError("Kokoro sentence chunker produced no audio.")
        combined = np.concatenate(audio_chunks)
        pcm = (np.clip(combined, -1.0, 1.0) * 32767.0).astype(np.int16)
        with tempfile.TemporaryDirectory(prefix="apex_kokoro_chunks_") as temp_dir:
            wav_path = Path(temp_dir) / "voice.wav"
            with wave.open(str(wav_path), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(sample_rate)
                wav_file.writeframes(pcm.tobytes())
                measured_duration = wav_file.getnframes() / float(wav_file.getframerate())
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                raise RuntimeError("Kokoro sentence-chunk synthesis requires ffmpeg to encode MP3.")
            completed = subprocess.run(
                [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-i", str(wav_path),
                 "-codec:a", "libmp3lame", "-q:a", "2", "-f", "mp3", str(output_mp3)],
                capture_output=True, text=True, check=False,
            )
            if completed.returncode != 0:
                raise RuntimeError(f"ffmpeg MP3 encoding failed: {completed.stderr[-500:]}")
        if not timestamps:
            raise RuntimeError("Kokoro sentence-chunk timing produced no word timestamps.")
        return timestamps, measured_duration

    @staticmethod
    def _format_srt_time(seconds: float) -> str:
        millis = max(0, int(round(seconds * 1000)))
        hours, millis = divmod(millis, 3_600_000)
        minutes, millis = divmod(millis, 60_000)
        whole, millis = divmod(millis, 1000)
        return f"{hours:02d}:{minutes:02d}:{whole:02d},{millis:03d}"

    @staticmethod
    def _wrap_two_lines(text: str, max_chars: int = 42) -> str:
        tokens = text.split()
        lines: list[str] = []
        current = ""
        for token in tokens:
            candidate = f"{current} {token}".strip()
            if current and len(candidate) > max_chars and len(lines) < 1:
                lines.append(current)
                current = token
            else:
                current = candidate
        if current:
            lines.append(current)
        if len(lines) > 2:
            lines = [lines[0], " ".join(lines[1:])]
        return "\n".join(lines)

    def _subtitle_cues(self, words: list[WordTimestamp]) -> list[tuple[float, float, str]]:
        cues: list[tuple[float, float, str]] = []
        batch: list[WordTimestamp] = []
        for stamp in words:
            if batch and (len(batch) >= 10 or stamp.end_sec - batch[0].start_sec > 6.5):
                cues.append((batch[0].start_sec, batch[-1].end_sec, self._wrap_two_lines(" ".join(w.word for w in batch))))
                batch = []
            batch.append(stamp)
            if re.search(r"[.!?]$", stamp.word) and len(batch) >= 3 and batch[-1].end_sec - batch[0].start_sec >= 1.2:
                cues.append((batch[0].start_sec, batch[-1].end_sec, self._wrap_two_lines(" ".join(w.word for w in batch))))
                batch = []
        if batch:
            cues.append((batch[0].start_sec, batch[-1].end_sec, self._wrap_two_lines(" ".join(w.word for w in batch))))
        adjusted: list[tuple[float, float, str]] = []
        for start, end, content in cues:
            if end < start + 1.2:
                end = start + 1.2
            end = min(end, start + 6.5)
            adjusted.append((start, max(start + 0.15, end), content))
        return adjusted

    def _write_subtitles(self, words: list[WordTimestamp], srt_path: Path, ass_path: Path) -> None:
        cues = self._subtitle_cues(words)
        if not cues:
            raise RuntimeError("Cannot write subtitles without real word timestamps.")
        srt_lines: list[str] = []
        ass_events = [
            "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1920", "PlayResY: 1080", "",
            "[V4+ Styles]", "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            "Style: SWC,Arial,46,&H00FFFFFF,&H000000FF,&H00101010,&H78000000,0,0,0,0,100,100,0,0,1,2.5,0.8,2,100,100,130,1",
            "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
        for index, (start, end, content) in enumerate(cues, start=1):
            srt_lines.extend([str(index), f"{self._format_srt_time(start)} --> {self._format_srt_time(end)}", content, ""])
            ass_text = content.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")
            ass_events.append(f"Dialogue: 0,{self._format_ass_time(start)},{self._format_ass_time(end)},SWC,,0,0,0,,{ass_text}")
        self._atomic_text(srt_path, "\n".join(srt_lines).rstrip() + "\n")
        self._atomic_text(ass_path, "\n".join(ass_events) + "\n")

    @staticmethod
    def _format_ass_time(seconds: float) -> str:
        centiseconds = max(0, int(round(seconds * 100)))
        hours, centiseconds = divmod(centiseconds, 360000)
        minutes, centiseconds = divmod(centiseconds, 6000)
        whole, centiseconds = divmod(centiseconds, 100)
        return f"{hours}:{minutes:02d}:{whole:02d}.{centiseconds:02d}"

    @staticmethod
    def _atomic_text(path: Path, content: str) -> None:
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)

    @staticmethod
    def _probe_audio_duration(audio_path: Path) -> Optional[float]:
        ffprobe = shutil.which("ffprobe")
        if not ffprobe:
            return None
        completed = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of",
             "default=noprint_wrappers=1:nokey=1", str(audio_path)],
            capture_output=True, text=True, check=False)
        if completed.returncode != 0:
            return None
        try:
            value = float(completed.stdout.strip())
            return value if value > 0 else None
        except (ValueError, TypeError):
            return None

    def synthesize_track(self, text: str, lang_code: str, config: ChannelConfig, out_dir: Path) -> LanguageTrack:
        lang = str(lang_code).lower().split("-")[0]
        if lang not in {"en", "hi"}:
            raise ValueError("lang_code must resolve to 'en' or 'hi'.")
        if lang not in config.voices:
            raise ValueError(f"Channel {config.channel_id} has no voice configuration for {lang}.")
        narration = normalize_for_tts(text, lang)
        if len(narration) < 20:
            raise ValueError("Narration text must contain at least 20 characters after normalization.")
        voice_config = config.voices[lang]
        voice = voice_config.primary_voice
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        audio_path = out_dir / f"voice_{lang}.mp3"
        audio_tmp = audio_path.with_name(audio_path.name + ".tmp")

        provider_used: str
        words: list[WordTimestamp]
        duration_sec: float
        kokoro = self._kokoro_components() if voice_config.primary_provider == "kokoro_onnx" else None
        if kokoro is not None:
            try:
                if kokoro[1] is None:
                    words, duration_sec = self._kokoro_synthesize_sentence_chunks(kokoro[0], narration, voice, lang, audio_tmp)
                else:
                    words, duration_sec = self._kokoro_synthesize(kokoro[0], kokoro[1], narration, voice, lang, audio_tmp)
                audio_tmp.replace(audio_path)
                provider_used = "kokoro_onnx"
            except (RuntimeError, OSError, ValueError, ImportError, TypeError):
                audio_tmp.unlink(missing_ok=True)
                words, duration_sec, kokoro = [], 0.0, None
        else:
            words, duration_sec = [], 0.0

        if kokoro is None:
            fallback_provider = voice_config.primary_provider if voice_config.primary_provider == "edge_tts" else voice_config.fallback_provider
            fallback_voice = voice if fallback_provider == voice_config.primary_provider else voice_config.fallback_voice
            if fallback_provider != "edge_tts":
                raise RuntimeError(f"No supported TTS engine is available for provider {fallback_provider!r}.")
            audio_bytes, words = self._synthesize_edge(narration, fallback_voice, voice_config.rate, voice_config.pitch)
            audio_tmp.write_bytes(audio_bytes)
            audio_tmp.replace(audio_path)
            duration_sec = self._probe_audio_duration(audio_path) or max((word.end_sec for word in words), default=0.0)
            provider_used = "edge_tts"
        if not words or duration_sec <= 0:
            raise RuntimeError("TTS completed without usable exact word timing metadata.")
        words.sort(key=lambda item: (item.start_sec, item.end_sec))
        previous_end = 0.0
        for word in words:
            if word.start_sec < previous_end - 0.02 or word.end_sec < word.start_sec:
                raise RuntimeError("TTS provider returned non-monotonic word boundaries.")
            previous_end = word.end_sec
        srt_path, ass_path = out_dir / f"voice_{lang}.srt", out_dir / f"voice_{lang}.ass"
        self._write_subtitles(words, srt_path, ass_path)
        return LanguageTrack(
            lang_code=lang, narration_text=narration, voice_provider=provider_used,
            voice_id=voice_config.primary_voice if provider_used == "kokoro_onnx" else
                    (voice_config.fallback_voice if voice_config.primary_provider != "edge_tts" else voice_config.primary_voice),
            audio_path=str(audio_path), subtitle_path=str(srt_path), duration_sec=round(duration_sec, 6), words=words)
