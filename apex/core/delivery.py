from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping, Optional

import httpx


TELEGRAM_VIDEO_LIMIT_BYTES = 48 * 1024 * 1024


class TelegramNotifier:
    def __init__(self, env: Optional[Mapping[str, str]] = None) -> None:
        values = os.environ if env is None else env
        self.token = str(values.get("TELEGRAM_BOT_TOKEN", "")).strip()
        self.chat_id = str(values.get("TELEGRAM_CHAT_ID", "")).strip()

    def send_message(self, text: str) -> bool:
        if not self.token or not self.chat_id or not str(text).strip():
            return False
        try:
            response = httpx.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                data={"chat_id": self.chat_id, "text": str(text), "parse_mode": "HTML",
                    "disable_web_page_preview": "true"},
                timeout=30.0,
            )
            return response.status_code == 200 and bool(response.json().get("ok"))
        except (httpx.HTTPError, ValueError, TypeError):
            return False

    @staticmethod
    def _scorecard(qc_report: dict[str, Any], summary: dict[str, Any],
                   release_url: str) -> str:
        languages = qc_report.get("language_reports", {})
        selected = next(iter(languages.values()), {}) if isinstance(languages, dict) else {}
        checks = selected.get("checks", {}) if isinstance(selected, dict) else {}
        metrics = selected.get("metrics", {}) if isinstance(selected, dict) else {}
        width, height = metrics.get("width"), metrics.get("height")
        resolution = f"{width}×{height}" if width and height else "1920×1080 target"
        fps = metrics.get("fps", "24 target")
        black_bars = checks.get("full_bleed_edges", checks.get("black_bars", "not reported"))
        audio_metrics = metrics.get("audio_volume", {})
        mean_db = audio_metrics.get("mean_volume_db") if isinstance(audio_metrics, dict) else None
        target_lufs = selected.get("target_lufs", qc_report.get("target_lufs", "not specified"))
        audio = checks.get("audio_non_silence_and_peak", "not reported")
        audio_text = f"{audio} (target {target_lufs} LUFS; measured mean {mean_db} dB)" if mean_db is not None else f"{audio} (target {target_lufs} LUFS)"
        fallbacks = summary.get("fallbacks_used", [])
        fallback_text = ", ".join(str(item.get("shot_id", item)) for item in fallbacks) if fallbacks else "None"
        return (
            "<b>APEX Director QC Scorecard</b>\n"
            f"Resolution: {resolution}\nFPS: {fps}\n"
            f"Black-bar/full-bleed check: {black_bars}\nAudio LUFS/peak check: {audio_text}\n"
            f"GPU: {summary.get('gpu_name', 'unknown')} | NVENC used: {summary.get('nvenc_used', False)}\n"
            f"Fallbacks used: {fallback_text}\n"
            f"<a href=\"{release_url}\">Download EN/HI HD masters and QC report</a>\n"
            "Surgical repair: rerun Phase A with mode=fix_shot_only and the affected shot ID."
        )

    def send_preview_and_scorecard(self, preview_mp4: Path, qc_report: dict[str, Any],
                                   summary: dict[str, Any], release_url: str,
                                   thumb_path: Optional[Path] = None) -> bool:
        preview = Path(preview_mp4)
        if not self.token or not self.chat_id or not preview.is_file():
            return False
        if preview.stat().st_size >= TELEGRAM_VIDEO_LIMIT_BYTES:
            return False
        caption = self._scorecard(qc_report, summary, release_url)
        if len(caption) > 1024:
            caption = caption[:1019] + "…"
        files: dict[str, Any] = {"video": (preview.name, preview.open("rb"), "video/mp4")}
        try:
            data: dict[str, str] = {"chat_id": self.chat_id, "caption": caption, "supports_streaming": "true"}
            if thumb_path is not None:
                thumb = Path(thumb_path)
                if thumb.is_file():
                    files["thumbnail"] = (thumb.name, thumb.open("rb"), "image/jpeg")
            response = httpx.post(
                f"https://api.telegram.org/bot{self.token}/sendVideo",
                data=data, files=files, timeout=90.0,
            )
            return response.status_code == 200 and bool(response.json().get("ok"))
        except (httpx.HTTPError, OSError, ValueError, TypeError):
            return False
        finally:
            for value in files.values():
                handle = value[1] if isinstance(value, tuple) and len(value) > 1 else None
                if hasattr(handle, "close"):
                    handle.close()


def _build_youtube_service(env: Mapping[str, str]) -> Any:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    client_id = str(env.get("YOUTUBE_CLIENT_ID", "")).strip()
    client_secret = str(env.get("YOUTUBE_CLIENT_SECRET", "")).strip()
    refresh_token = str(env.get("YOUTUBE_REFRESH_TOKEN", "")).strip()
    if not all((client_id, client_secret, refresh_token)):
        raise RuntimeError("YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN are required.")
    credentials = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    credentials.refresh(Request())
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def upload_youtube_private_draft(video_path: Path, metadata: dict[str, Any], qc_report_path: Path,
                                 thumbnail_path: Optional[Path] = None,
                                 subtitle_paths: Optional[dict[str, Path]] = None) -> dict[str, Any]:
    video = Path(video_path)
    qc_path = Path(qc_report_path)
    if not video.is_file() or video.stat().st_size == 0:
        raise FileNotFoundError(f"YouTube upload video is missing or empty: {video}")
    if not qc_path.is_file():
        raise FileNotFoundError(f"Master QC report is missing: {qc_path}")
    qc_report = json.loads(qc_path.read_text(encoding="utf-8"))
    if qc_report.get("passed") is not True:
        raise RuntimeError("YouTube upload blocked: master_qc_report.json must contain passed=true.")
    env = os.environ
    service = _build_youtube_service(env)
    snippet = {
        "title": str(metadata.get("title") or video.stem)[:100],
        "description": str(metadata.get("description") or ""),
        "tags": list(metadata.get("tags") or []),
        "categoryId": str(metadata.get("categoryId") or "27"),
    }
    body = {"snippet": snippet, "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False}}
    from googleapiclient.http import MediaFileUpload

    request = service.videos().insert(
        part="snippet,status",
        body=body,
        media_body=MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True),
    )
    response = request.execute()
    video_id = str(response.get("id", "")).strip()
    if not video_id:
        raise RuntimeError("YouTube did not return a video ID after upload.")
    if thumbnail_path is not None and Path(thumbnail_path).is_file():
        service.thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg"),
        ).execute()
    for language, subtitle in (subtitle_paths or {}).items():
        subtitle_file = Path(subtitle)
        if not subtitle_file.is_file():
            continue
        service.captions().insert(
            part="snippet",
            body={"snippet": {"videoId": video_id, "language": str(language), "name": f"{language.upper()} subtitles",
                "isDraft": True}},
            media_body=MediaFileUpload(str(subtitle_file), mimetype="application/octet-stream"),
        ).execute()
    return {"status": "uploaded_private", "video_id": video_id, "privacy_status": "private"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="APEX Telegram delivery and guarded YouTube uploader.")
    sub = parser.add_subparsers(dest="command", required=True)
    message = sub.add_parser("telegram-message")
    message.add_argument("--text", required=True)
    preview = sub.add_parser("telegram-preview-scorecard")
    preview.add_argument("--preview", type=Path, required=True)
    preview.add_argument("--qc", type=Path, required=True)
    preview.add_argument("--summary", type=Path, required=True)
    preview.add_argument("--release-url", required=True)
    preview.add_argument("--thumb", type=Path)
    youtube = sub.add_parser("youtube-private-draft")
    youtube.add_argument("--video", type=Path, required=True)
    youtube.add_argument("--qc", type=Path, required=True)
    youtube.add_argument("--metadata", type=Path, required=True)
    youtube.add_argument("--thumb", type=Path)
    youtube.add_argument("--subtitle", action="append", default=[])
    args = parser.parse_args(argv)
    try:
        notifier = TelegramNotifier()
        if args.command == "telegram-message":
            ok = notifier.send_message(args.text)
            print(json.dumps({"sent": ok}))
            return 0 if ok else 1
        if args.command == "telegram-preview-scorecard":
            qc = json.loads(args.qc.read_text(encoding="utf-8"))
            summary = json.loads(args.summary.read_text(encoding="utf-8"))
            ok = notifier.send_preview_and_scorecard(args.preview, qc, summary, args.release_url, args.thumb)
            print(json.dumps({"sent": ok}))
            return 0 if ok else 1
        metadata = json.loads(args.metadata.read_text(encoding="utf-8"))
        subtitles: dict[str, Path] = {}
        for value in args.subtitle:
            language, separator, filename = value.partition("=")
            if not separator:
                raise ValueError("--subtitle must use LANG=PATH.")
            subtitles[language] = Path(filename)
        result = upload_youtube_private_draft(args.video, metadata, args.qc, args.thumb, subtitles)
        print(json.dumps(result))
        notifier.send_message(f"APEX YouTube private draft uploaded: https://youtu.be/{result['video_id']}")
        return 0
    except Exception as exc:
        print(f"APEX delivery failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
