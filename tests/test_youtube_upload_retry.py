import ast
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "scripts" / "13b_youtube_upload.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
UPLOAD_FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "upload_video"
)
REVIEW_FINDINGS_FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "_director_review_findings"
)
CREDENTIALS_FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef)
    and node.name == "credentials_from_environment"
)
PRIVACY_FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "resolve_privacy_status"
)


class UploadRequest:
    def __init__(self, result):
        self.result = result

    def next_chunk(self):
        if isinstance(self.result, Exception):
            raise self.result
        return None, self.result

    def execute(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class RedirectMissingLocation(Exception):
    pass


class UploadResource:
    def __init__(self, results):
        self.results = iter(results)
        self.insert_count = 0
        self.insert_arguments = []

    def insert(self, **kwargs):
        self.insert_count += 1
        self.insert_arguments.append(kwargs)
        return UploadRequest(next(self.results))


class YouTubeClient:
    def __init__(self, results):
        self.resource = UploadResource(results)

    def videos(self):
        return self.resource


def load_upload_function():
    module = ast.Module(body=[UPLOAD_FUNCTION], type_ignores=[])
    media_upload_calls = []

    def media_file_upload(*args, **kwargs):
        media_upload_calls.append((args, kwargs))
        return object()

    namespace = {
        "MediaFileUpload": media_file_upload,
        "RedirectMissingLocation": RedirectMissingLocation,
        "time": time,
        "print": print,
    }
    exec(compile(module, str(SOURCE), "exec"), namespace)
    upload = namespace["upload_video"]
    upload.media_upload_calls = media_upload_calls
    return upload


def load_review_findings_function():
    module = ast.Module(body=[REVIEW_FINDINGS_FUNCTION], type_ignores=[])
    namespace = {}
    exec(compile(module, str(SOURCE), "exec"), namespace)
    return namespace["_director_review_findings"]


def load_credentials_function():
    module = ast.Module(body=[CREDENTIALS_FUNCTION], type_ignores=[])
    refresh_calls = []

    class FakeCredentials:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def refresh(self, request):
            refresh_calls.append(request)

    class FakeRequest:
        pass

    def block_upload(reason):
        raise SystemExit(reason)

    namespace = {
        "os": __import__("os"),
        "Credentials": FakeCredentials,
        "Request": FakeRequest,
        "SCOPES": ("youtube.upload",),
        "block_upload": block_upload,
    }
    exec(compile(module, str(SOURCE), "exec"), namespace)
    credentials = namespace["credentials_from_environment"]
    credentials.refresh_calls = refresh_calls
    return credentials, FakeCredentials, FakeRequest


def load_privacy_function():
    module = ast.Module(body=[PRIVACY_FUNCTION], type_ignores=[])
    namespace = {}
    exec(compile(module, str(SOURCE), "exec"), namespace)
    return namespace["resolve_privacy_status"]


class YouTubeUploadRetryTests(unittest.TestCase):
    def test_environment_credentials_refresh_without_local_pickle(self):
        credentials_from_environment, credentials_type, request_type = (
            load_credentials_function()
        )
        values = {
            "YOUTUBE_CLIENT_ID": "client-id",
            "YOUTUBE_CLIENT_SECRET": "client-secret",
            "YOUTUBE_REFRESH_TOKEN": "refresh-token",
        }
        with patch.dict("os.environ", values):
            credentials = credentials_from_environment()

        self.assertIsInstance(credentials, credentials_type)
        self.assertEqual(
            credentials.kwargs["refresh_token"],
            "refresh-token",
        )
        self.assertEqual(len(credentials_from_environment.refresh_calls), 1)
        self.assertIsInstance(
            credentials_from_environment.refresh_calls[0],
            request_type,
        )

    def test_partial_environment_credentials_fail_closed(self):
        credentials_from_environment, _, _ = load_credentials_function()
        values = {
            "YOUTUBE_CLIENT_ID": "client-id",
            "YOUTUBE_CLIENT_SECRET": "",
            "YOUTUBE_REFRESH_TOKEN": "refresh-token",
        }
        with patch.dict("os.environ", values):
            with self.assertRaisesRegex(SystemExit, "must all be configured"):
                credentials_from_environment()

    def test_privacy_defaults_to_private_and_accepts_explicit_values(self):
        resolve_privacy = load_privacy_function()
        self.assertEqual(resolve_privacy({}, None), "private")
        for value in ("private", "unlisted", "public"):
            self.assertEqual(resolve_privacy({}, value), value)
        with self.assertRaisesRegex(ValueError, "privacy"):
            resolve_privacy({}, "friends")

    def test_director_upload_gate_applies_configured_thresholds(self):
        from factory.upload_gate import director_upload_blockers

        review = {
            "scores": {"overall": 84},
            "compliance_summary": {"fail": 0, "score": 92},
            "ai_pass5_prediction": {"readiness_verdict": "PUBLISH_NOW"},
        }
        self.assertEqual(
            director_upload_blockers(
                review,
                minimum_score=85,
                minimum_compliance_score=95,
            ),
            [
                "Director overall score 84 is below the required 85",
                "Director compliance score 92 is below the required 95",
            ],
        )

    def test_advisory_failures_do_not_block_good_score_and_fail_count_wins(self):
        review_findings = load_review_findings_function()
        blockers, advisories = review_findings({
            "scores": {"overall": 85.12, "grade": "A- (Very Good)"},
            "compliance_audit": {
                "§53_title_thumb": {"status": "FAIL"},
            },
            "compliance_summary": {"fail": 4, "fail_count": 0},
        })

        self.assertEqual(blockers, [])
        self.assertEqual(advisories, ["§53_title_thumb=FAIL"])

    def test_low_score_and_critical_audit_failures_block(self):
        review_findings = load_review_findings_function()
        blockers, _ = review_findings({
            "scores": {"overall": 79.99},
            "compliance_audit": {
                "§52_thumbnail_variants": {"status": "FAIL"},
                "§55_cta": {"status": "FAIL"},
            },
        })

        self.assertEqual(
            blockers,
            [
                "scores.overall=79.99",
                "§52_thumbnail_variants=FAIL",
                "§55_cta=FAIL",
            ],
        )

    def test_grade_fallback_and_missing_thumbnail_variants(self):
        review_findings = load_review_findings_function()
        blockers, _ = review_findings({
            "scores": {"grade": "B+ (Good)"},
            "compliance_audit": {
                "§52_thumbnail_variants": {
                    "status": "WARN",
                    "missing_files": ["thumbnail_v2_person.jpg"],
                },
            },
        })

        self.assertEqual(blockers, ["§52_thumbnail_variants=WARN"])

    def test_upload_error_rebuilds_request_and_resumes(self):
        client = YouTubeClient([
            RuntimeError("missing location"),
            {"id": "uploaded-video"},
        ])
        upload = load_upload_function()

        output = StringIO()
        with redirect_stdout(output), patch("time.sleep"):
            response = upload(client, Path("video.mp4"), {})

        self.assertEqual(response, {"id": "uploaded-video"})
        self.assertEqual(client.resource.insert_count, 2)
        self.assertIn(
            "upload attempt 1/3 failed (RuntimeError): missing location",
            output.getvalue(),
        )

    def test_raises_after_three_upload_failures(self):
        client = YouTubeClient([
            RuntimeError("first"),
            RuntimeError("second"),
            RuntimeError("third"),
        ])
        upload = load_upload_function()

        with patch("builtins.print"), patch("time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "third"):
                upload(client, Path("video.mp4"), {})

        self.assertEqual(client.resource.insert_count, 3)

    def test_redirect_missing_location_rebuilds_upload_request(self):
        client = YouTubeClient([
            RedirectMissingLocation("missing redirect location"),
            {"id": "uploaded-video"},
        ])
        upload = load_upload_function()

        output = StringIO()
        with redirect_stdout(output), patch("time.sleep"):
            response = upload(client, Path("video.mp4"), {})

        self.assertEqual(response, {"id": "uploaded-video"})
        self.assertEqual(client.resource.insert_count, 2)
        self.assertIn("WARN:", output.getvalue())
        self.assertIn("RedirectMissingLocation", output.getvalue())

    def test_three_redirect_failures_fall_back_to_non_resumable_upload(self):
        client = YouTubeClient([
            RedirectMissingLocation("first"),
            RedirectMissingLocation("second"),
            RedirectMissingLocation("third"),
            {"id": "uploaded-video"},
        ])
        upload = load_upload_function()

        with patch("builtins.print"), patch("time.sleep"):
            response = upload(client, Path("video.mp4"), {})

        self.assertEqual(response, {"id": "uploaded-video"})
        self.assertEqual(client.resource.insert_count, 4)
        args, kwargs = upload.media_upload_calls[-1]
        self.assertEqual(args, ("video.mp4",))
        self.assertEqual(kwargs, {"mimetype": "video/*", "resumable": False})

    def test_build_uses_authorized_http_with_redirects_disabled(self):
        source = SOURCE.read_text(encoding="utf-8")
        self.assertIn("http_obj.follow_redirects = False", source)
        self.assertIn(
            'build("youtube", "v3", http=authorized_http)',
            source,
        )


if __name__ == "__main__":
    unittest.main()
