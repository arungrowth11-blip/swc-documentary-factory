"""
YouTube Upload
Uploads private with subtitles + thumbnail + SEO
"""
import os
import json
import pickle
import sys
import time
import httplib2
from httplib2.error import RedirectMissingLocation
from pathlib import Path
import yaml
from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_httplib2 import AuthorizedHttp
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

FACTORY_DIR = Path(__file__).resolve().parent.parent / "factory"
REPO_ROOT = FACTORY_DIR.parent
sys.path.insert(0, str(FACTORY_DIR))
from validate import validate_srt, validate_upload_metadata
from upload_gate import director_upload_blockers

load_dotenv(
    os.environ.get("SWC_ENV_FILE", str(REPO_ROOT / "config" / ".env")),
    override=False,
)

# ============================================================
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]

CLIENT_SECRET = Path(
    os.environ.get("SWC_YOUTUBE_CLIENT_SECRET_FILE")
    or os.environ.get("SWC_YOUTUBE_CLIENT_SECRET")
    or str(REPO_ROOT / "config" / "client_secret.json")
).expanduser()
TOKEN_FILE = Path(
    os.environ.get(
        "SWC_YOUTUBE_TOKEN_FILE",
        str(REPO_ROOT / "config" / "youtube_token.pickle"),
    )
).expanduser()

WORKING = Path(os.environ.get("SWC_WORKING_DIR", str(REPO_ROOT / "working")))
TOPIC_SLUG = os.environ.get("SWC_TOPIC_SLUG", "DYNAMIC_TOPIC_FOLDER")
candidates = sorted(
    (p for p in WORKING.glob(f"*{TOPIC_SLUG}/documentary_package.json")
     if p.parent.name == TOPIC_SLUG or p.parent.name.endswith(f"_{TOPIC_SLUG}")),
    key=lambda p: p.parent.name,
)
package_override = os.environ.get("SWC_PACKAGE_DIR")
if package_override:
    candidates = [Path(package_override) / "documentary_package.json"]
if not candidates:
    print("❌ Package not found")
    exit(1)

package_file = candidates[-1]
output_dir = package_file.parent

VIDEO_FILE = output_dir / "SWC_FINAL_video.mp4"
AUDIO_FILE = output_dir / "voice_en.mp3"
SRT_EN = output_dir / "subtitles_en.srt"
SRT_HI = output_dir / "subtitles_hi.srt"

# Load package for SEO
with open(package_file, "r", encoding="utf-8") as f:
    package = json.load(f)
TOPIC = package.get("topic") or TOPIC_SLUG

# Find best thumbnail
THUMB_DIR = output_dir / "thumbnails"
thumbs = sorted(
    path for path in THUMB_DIR.glob("thumbnail_*.jpg")
    if path.is_file() and path.stat().st_size > 0
)
THUMB_FILE = thumbs[0] if thumbs else None
UPLOAD_RECORD = output_dir / "youtube_upload.json"

config_path = Path(
    os.environ.get("SWC_CONFIG_PATH", str(REPO_ROOT / "factory" / "config_video2.yaml"))
)
try:
    with config_path.open("r", encoding="utf-8-sig") as stream:
        config = yaml.safe_load(stream)
except (OSError, yaml.YAMLError) as exc:
    raise SystemExit(f"Upload blocked: cannot read config {config_path}: {exc}")


def block_upload(reason):
    raise SystemExit(f"Upload blocked: {reason}")


def resolve_privacy_status(upload_config, env_status=None):
    configured_status = (
        env_status
        if env_status is not None
        else upload_config.get("privacy", "private")
    )
    privacy_status = str(configured_status).strip().lower()
    if privacy_status not in {"private", "unlisted", "public"}:
        raise ValueError(
            "YouTube privacy must be one of private, unlisted, or public"
        )
    return privacy_status


def credentials_from_environment():
    credential_values = {
        "YOUTUBE_CLIENT_ID": os.environ.get("YOUTUBE_CLIENT_ID", "").strip(),
        "YOUTUBE_CLIENT_SECRET": os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip(),
        "YOUTUBE_REFRESH_TOKEN": os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip(),
    }
    configured_values = [bool(value) for value in credential_values.values()]
    if not any(configured_values):
        return None
    if not all(configured_values):
        block_upload(
            "YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, and "
            "YOUTUBE_REFRESH_TOKEN must all be configured together"
        )

    credentials = Credentials(
        token=None,
        refresh_token=credential_values["YOUTUBE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=credential_values["YOUTUBE_CLIENT_ID"],
        client_secret=credential_values["YOUTUBE_CLIENT_SECRET"],
        scopes=SCOPES,
    )
    credentials.refresh(Request())
    return credentials


def validate_director_review_for_upload(review, upload_config):
    minimum_score = upload_config.get("minimum_director_score", 80)
    minimum_compliance_score = upload_config.get("minimum_compliance_score")
    return director_upload_blockers(
        review,
        minimum_score=minimum_score,
        minimum_compliance_score=minimum_compliance_score,
    )


upload_config = config.get("upload", {})
if not isinstance(upload_config, dict):
    block_upload("upload configuration must be a mapping")
try:
    PRIVACY_STATUS = resolve_privacy_status(
        upload_config,
        os.environ.get("YOUTUBE_PRIVACY_STATUS"),
    )
except ValueError as exc:
    block_upload(str(exc))


def _director_review_findings(review):
    blockers = []
    advisories = []
    if not isinstance(review, dict):
        review = {}

    scores = review.get("scores", {})
    if not isinstance(scores, dict):
        scores = {}
    overall = scores.get("overall")
    if isinstance(overall, (int, float)) and not isinstance(overall, bool):
        if overall < 80:
            blockers.append(f"scores.overall={overall}")
    else:
        grade = scores.get("grade")
        grade_token = grade.strip().upper().split()[0] if isinstance(grade, str) and grade.strip() else ""
        if grade_token in {"A+", "A", "A-", "B+"}:
            pass
        elif grade_token in {"B", "C+", "C", "D"}:
            blockers.append(f"scores.grade={grade}")
        else:
            advisories.append("scores.overall=unavailable")

    audit = review.get("compliance_audit", {})
    if not isinstance(audit, dict):
        audit = {}
    for rule, finding in audit.items():
        status = finding.get("status") if isinstance(finding, dict) else finding
        status_text = str(status).strip().upper()
        missing_variants = False
        if rule == "§52_thumbnail_variants" and isinstance(finding, dict):
            missing_variants = status_text.startswith("FAIL")
            for key in ("missing", "missing_files", "missing_variants", "files_missing"):
                value = finding.get(key)
                if value is True or isinstance(value, (list, tuple, str)) and bool(value):
                    missing_variants = True
            detail = finding.get("detail", "")
            if isinstance(detail, str) and "missing" in detail.lower():
                missing_variants = True
        elif rule == "§52_thumbnail_variants":
            missing_variants = status_text.startswith("FAIL")

        if missing_variants:
            blockers.append(f"{rule}={status_text or finding}")
        elif rule == "§55_cta" and status_text.startswith("FAIL"):
            blockers.append(f"{rule}={status_text}")
        elif status_text.startswith("FAIL"):
            advisories.append(f"{rule}={status_text}")

    summary = review.get("compliance_summary", {})
    if isinstance(summary, dict):
        failures = summary.get("fail_count", summary.get("fail"))
        if isinstance(failures, int) and not isinstance(failures, bool) and failures > 0:
            advisories.append(f"compliance_summary.fail_count={failures}")

    return blockers, advisories


def save_upload_record(record):
    temporary = UPLOAD_RECORD.with_name(UPLOAD_RECORD.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(record, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    if temporary.stat().st_size == 0:
        raise OSError(f"Upload record write was empty: {temporary}")
    temporary.replace(UPLOAD_RECORD)


def _attach_multilang_audio(youtube, video_id, audio_path, language="hi"):
    """Upload a multi-language audio track to an existing YouTube video."""
    body = {
        "snippet": {
            "videoId": video_id,
            "language": language,
            "name": f"{language.upper()} dub",
        }
    }
    try:
        media = MediaFileUpload(audio_path, mimetype="audio/mpeg", resumable=True)
        request = youtube.videoTrainings().insert(
            part="snippet", body=body, media_body=media
        )
        response = request.execute()
        print(f"[HINDI] Attached audio track: {response.get('id', 'OK')}")
    except Exception as exc:
        print(f"[HINDI] WARN: multi-language attach failed (API may need allowlist): {exc}")


def upload_video(youtube, video_file, body):
    for attempt in range(3):
        media = MediaFileUpload(
            str(video_file), chunksize=1024 * 1024, resumable=True
        )
        request = youtube.videos().insert(
            part="snippet,status", body=body, media_body=media
        )
        response = None
        last_pct = -1
        redirect_error = None
        try:
            while response is None:
                try:
                    status, response = request.next_chunk()
                except RedirectMissingLocation as exc:
                    print(
                        f"   WARN: upload attempt {attempt + 1}/3 received "
                        f"RedirectMissingLocation; recreating request: {exc}"
                    )
                    redirect_error = exc
                    break
                if status:
                    pct = int(status.progress() * 100)
                    if pct != last_pct and pct % 2 == 0:
                        print(f"   Upload: {pct}%")
                        last_pct = pct
            if response is not None:
                return response
        except Exception as exc:
            print(
                f"   WARN: upload attempt {attempt + 1}/3 failed "
                f"({type(exc).__name__}): {exc}"
            )
            if attempt == 2:
                raise
            time.sleep(5)
        if redirect_error is not None:
            if attempt == 2:
                print(
                    "   WARN: resumable upload still received "
                    "RedirectMissingLocation after 3 attempts; "
                    "retrying as a non-resumable upload"
                )
                media = MediaFileUpload(
                    str(video_file), mimetype="video/*", resumable=False
                )
                request = youtube.videos().insert(
                    part="snippet,status", body=body, media_body=media
                )
                return request.execute()
            time.sleep(5)


print("=" * 74)
print(f"📤 YOUTUBE UPLOAD - {TOPIC}")
print("=" * 74)
print()

# Verify files
print("📁 Files:")
for f, name in [
    (VIDEO_FILE, "Video"),
    (AUDIO_FILE, "English audio"),
    (SRT_EN, "English subtitles"),
    (SRT_HI, "Hindi subtitles"),
    (THUMB_FILE, "Thumbnail") if THUMB_FILE else (Path("x"), "Thumbnail"),
]:
    status = "✅" if f.exists() else "❌"
    size = f.stat().st_size / (1024*1024) if f.exists() else 0
    print(f"   {status} {name}: {size:.1f} MB")
env_oauth_values = (
    os.environ.get("YOUTUBE_CLIENT_ID"),
    os.environ.get("YOUTUBE_CLIENT_SECRET"),
    os.environ.get("YOUTUBE_REFRESH_TOKEN"),
)
if all(value and value.strip() for value in env_oauth_values):
    print("   ✅ OAuth client and refresh token: environment")
elif any(value and value.strip() for value in env_oauth_values):
    print("   ❌ OAuth environment credentials are incomplete")
elif CLIENT_SECRET.is_file():
    print(f"   ✅ OAuth client: {CLIENT_SECRET}")
else:
    local_client_files = sorted(
        (REPO_ROOT / "config").glob("client_secret*.json")
    )
    if local_client_files:
        CLIENT_SECRET = local_client_files[0]
        print(f"   ✅ OAuth client: {CLIENT_SECRET}")
    else:
        print("   ❌ OAuth client: no environment credentials or client_secret*.json")

if not VIDEO_FILE.exists():
    block_upload(f"video not found: {VIDEO_FILE}")
if VIDEO_FILE.stat().st_size == 0:
    block_upload(f"video is empty: {VIDEO_FILE}")
if not AUDIO_FILE.is_file() or AUDIO_FILE.stat().st_size == 0:
    block_upload(f"audio stream source missing or empty: {AUDIO_FILE}")
if THUMB_FILE is None or not THUMB_FILE.is_file() or THUMB_FILE.stat().st_size == 0:
    block_upload("a non-empty thumbnail_*.jpg is required")
subtitles_enabled = config.get("features", {}).get("generate_subtitles", True)
if subtitles_enabled:
    for subtitle_path in (SRT_EN, SRT_HI):
        if subtitle_path == SRT_HI and not config.get("subtitles", {}).get("burn_hindi", True):
            continue
        valid, issues = validate_srt(subtitle_path)
        if not valid:
            block_upload(f"invalid subtitle file {subtitle_path.name}: {'; '.join(issues)}")

try:
    with (output_dir / "director_review_full.json").open("r", encoding="utf-8-sig") as stream:
        review = json.load(stream)
except (OSError, json.JSONDecodeError, UnicodeError) as exc:
    block_upload(f"required Director review is missing or invalid: {exc}")
director_gate_blockers = validate_director_review_for_upload(review, upload_config)
if director_gate_blockers:
    block_upload("Director gate failed: " + "; ".join(director_gate_blockers))
review_blockers, review_advisories = _director_review_findings(review)
for advisory in review_advisories:
    print(f"[upload] WARN advisory: {advisory}")
if review_blockers:
    block_upload("; ".join(review_blockers))

titles = package.get("titles", [])
TITLE = next((title for title in titles if isinstance(title, str)), "")
seo = package.get("seo", {})
DESCRIPTION = seo.get("description", "")
valid, issues = validate_upload_metadata(package, config)
if not valid:
    block_upload("; ".join(issues))
tags = seo.get("tags", [])
if not isinstance(tags, list) or not tags or any(not isinstance(tag, str) for tag in tags):
    block_upload("SEO tags must be a non-empty array of text")
tags = tags[:15]

print()

# ============================================================
# AUTH
# ============================================================
print("🔐 Authenticating...")
print()

creds = credentials_from_environment()
persist_local_token = creds is None
if creds is None and TOKEN_FILE.exists():
    with open(TOKEN_FILE, "rb") as f:
        creds = pickle.load(f)

if not creds or not creds.valid:
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    else:
        if not CLIENT_SECRET.is_file():
            local_client_files = sorted(
                (REPO_ROOT / "config").glob("client_secret*.json")
            )
            if local_client_files:
                CLIENT_SECRET = local_client_files[0]
            else:
                block_upload(
                    "OAuth requires the YOUTUBE_* environment credentials or "
                    "a local config/client_secret*.json file"
                )
        flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES)
        creds = flow.run_local_server(port=0)
    if persist_local_token:
        tmp_token = TOKEN_FILE.with_name(TOKEN_FILE.name + ".tmp")
        with open(tmp_token, "wb") as f:
            pickle.dump(creds, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_token, TOKEN_FILE)

http_obj = httplib2.Http(timeout=300)
http_obj.follow_redirects = False
authorized_http = AuthorizedHttp(creds, http=http_obj)
youtube = build("youtube", "v3", http=authorized_http)
print("✅ Authenticated!")
print()

# ============================================================
# METADATA
# ============================================================
print(f"📝 Title: {TITLE}")
print(f"📝 Tags: {len(tags)}")
print(f"📝 Description: {len(DESCRIPTION)} chars")
print()

# ============================================================
# UPLOAD VIDEO (record the ID immediately to make retries idempotent)
# ============================================================
if UPLOAD_RECORD.exists():
    try:
        with UPLOAD_RECORD.open("r", encoding="utf-8-sig") as stream:
            upload_record = json.load(stream)
        if not isinstance(upload_record, dict):
            raise ValueError("record must be a JSON object")
        video_id = upload_record.get("video_id")
        if not isinstance(video_id, str) or not video_id.strip():
            raise ValueError("record has no video_id")
    except (OSError, json.JSONDecodeError, UnicodeError, ValueError) as exc:
        block_upload(f"upload record is invalid and a duplicate upload cannot be ruled out: {exc}")
    print(f"Resuming upload tasks for existing video {video_id}")
else:
    body = {
        "snippet": {
            "title": TITLE,
            "description": DESCRIPTION,
            "tags": tags,
            "categoryId": "27",
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": PRIVACY_STATUS,
            "selfDeclaredMadeForKids": False,
        },
    }
    response = upload_video(youtube, VIDEO_FILE, body)
    video_id = response.get("id") if isinstance(response, dict) else None
    if not video_id:
        raise RuntimeError("YouTube returned a successful upload response without a video id")
    upload_record = {
        "video_id": video_id,
        "title": TITLE,
        "privacy": PRIVACY_STATUS,
        "uploaded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "thumbnail_set": False,
        "captions_set": [],
    }
    save_upload_record(upload_record)
print()
print("✅ Video ready for attachment processing")
print(f"   Video ID: {video_id}")
print(f"   URL: https://youtu.be/{video_id}")
print()

# ---- HINDI DUBBING (post-upload) ----
hindi_mode = os.environ.get(
    "SWC_HINDI_MODE", config.get("hindi_mode", "youtube_auto")
)
if hindi_mode == "local_tts":
    print("\n[HINDI] Generating Hindi dubbed audio via youtube-dubber...")
    try:
        from youtube_dubber import dub
        import tempfile as _tf_hindi

        hindi_output_dir = _tf_hindi.mkdtemp(prefix="hindi_dub_")
        hindi_audio = dub(
            video_url=f"https://youtu.be/{video_id}",
            target_language="hi",
            output_dir=hindi_output_dir,
        )
        if hindi_audio and os.path.exists(hindi_audio):
            print(f"[HINDI] Generated: {hindi_audio}")
            _attach_multilang_audio(youtube, video_id, hindi_audio, language="hi")
        else:
            print("[HINDI] WARN: youtube-dubber returned no file — skipping attachment")
    except ImportError:
        print("[HINDI] WARN: youtube-dubber not installed — run: pip install youtube-dubber")
    except Exception as exc:
        print(f"[HINDI] WARN: dubbing failed (non-fatal): {exc}")
else:
    print("\n[HINDI] mode=youtube_auto — enable via YouTube Studio → Languages → Hindi (auto-dub)")

# ============================================================
# ATTACH THUMBNAIL
# ============================================================
attachment_errors = []
if not upload_record.get("thumbnail_set"):
    print("🖼️  Setting thumbnail...")
    try:
        youtube.thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(str(THUMB_FILE), mimetype="image/jpeg")
        ).execute()
        upload_record["thumbnail_set"] = True
        save_upload_record(upload_record)
        print(f"   ✅ Thumbnail set: {THUMB_FILE.name}")
    except Exception as e:
        print(f"   ❌ Thumbnail failed: {str(e)[:150]}")
        attachment_errors.append(f"Thumbnail: {type(e).__name__}: {e}")
print()

# ============================================================
# ATTACH SUBTITLES
# ============================================================
print("=" * 74)
print("📝 Attaching subtitles...")
print("=" * 74)
print()

captions_set = set(upload_record.get("captions_set", []))
for srt, lang, name in [
    (SRT_EN, "en", "English"),
    (SRT_HI, "hi", "हिंदी"),
]:
    if not subtitles_enabled:
        continue
    if lang == "hi" and not config.get("subtitles", {}).get("burn_hindi", True):
        continue
    if lang in captions_set:
        print(f"   ⏭️  {name}: already attached")
        continue
    try:
        youtube.captions().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": video_id,
                    "language": lang,
                    "name": name,
                    "isDraft": False,
                }
            },
            media_body=MediaFileUpload(str(srt))
        ).execute()
        captions_set.add(lang)
        upload_record["captions_set"] = sorted(captions_set)
        save_upload_record(upload_record)
        print(f"   ✅ {name} subtitles attached")
    except Exception as e:
        print(f"   ❌ {name}: {str(e)[:150]}")
        attachment_errors.append(f"{name}: {type(e).__name__}: {e}")

# ============================================================
# SUMMARY
# ============================================================
print()
print("=" * 74)
print("🎉 UPLOAD COMPLETE!")
print("=" * 74)
print()
print(f"📺 Video URL:      https://youtu.be/{video_id}")
print(f"🎬 Studio URL:     https://studio.youtube.com/video/{video_id}/edit")
print(f"📝 Title:          {TITLE}")
print()
print(f"⚠️  Video visibility is {PRIVACY_STATUS.upper()}")
print()
print("🎯 Next steps:")
print("   1. Open Studio URL above")
print("   2. Review description + tags")
print("   3. Add Hindi audio track (if YPP eligible)")
print("   4. Set visibility to PUBLIC")
print()
print("🚀 To make it public, open:")
if attachment_errors:
    raise SystemExit(
        "Video uploaded, but one or more attachments failed. "
        "Rerun this script to retry only the failed attachments: "
        + "; ".join(attachment_errors)
    )
print(f"   https://studio.youtube.com/video/{video_id}/edit")
print()