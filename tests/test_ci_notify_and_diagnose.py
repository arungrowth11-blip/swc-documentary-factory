import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from scripts import ci_notify_and_diagnose as diagnostics


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.payload = payload

    def json(self):
        return self.payload


class CiNotifyAndDiagnoseTests(unittest.TestCase):
    def test_redacts_environment_dotenv_bearer_and_oauth_values(self):
        with tempfile.TemporaryDirectory() as temporary:
            env_file = Path(temporary) / ".env"
            env_file.write_text(
                "CUSTOM_SECRET=dotenv-sensitive-value\n",
                encoding="utf-8",
            )
            values = diagnostics.collect_redaction_values(
                {
                    "GEMINI_API_KEY": "AIzaTestKey012345678901234567890",
                    "TELEGRAM_BOT_TOKEN": "123456:telegram-token-value",
                },
                env_file,
            )
            source = (
                "Bearer header-token-value\n"
                "GEMINI_API_KEY=AIzaTestKey012345678901234567890\n"
                "TELEGRAM_BOT_TOKEN=123456:telegram-token-value\n"
                "CUSTOM_SECRET=dotenv-sensitive-value\n"
                '{"client_secret":"oauth-sensitive","refresh_token":"refresh-sensitive"}'
            )

            redacted = diagnostics.redact_text(
                source,
                values + ["header-token-value", "oauth-sensitive", "refresh-sensitive"],
            )

            for secret in (
                "AIzaTestKey012345678901234567890",
                "123456:telegram-token-value",
                "dotenv-sensitive-value",
                "header-token-value",
                "oauth-sensitive",
                "refresh-sensitive",
            ):
                self.assertNotIn(secret, redacted)
            self.assertIn("Bearer [REDACTED]", redacted)
            oauth_json = json.loads(redacted.splitlines()[-1])
            self.assertEqual(oauth_json["client_secret"], "[REDACTED]")
            self.assertEqual(oauth_json["refresh_token"], "[REDACTED]")

    def test_provider_rotation_falls_through_429_and_503(self):
        response = FakeResponse(
            200,
            {
                "choices": [{
                    "message": {
                        "content": (
                            "- Verify the source MP4 exists.\n"
                            "- Check FFmpeg encoder availability.\n"
                            "- Re-run assembly after correcting the input."
                        )
                    }
                }]
            },
        )
        post = Mock(side_effect=[
            FakeResponse(429, {}),
            FakeResponse(503, {}),
            response,
        ])
        env = {
            "OPENROUTER_API_KEY": "openrouter-test-secret",
            "SAMBANOVA_API_KEY": "sambanova-test-secret",
            "MISTRAL_API_KEY": "mistral-test-secret",
        }

        provider, diagnosis, attempts = diagnostics.diagnose_with_providers(
            "Stage 6 failed during assembly.",
            env=env,
            post=post,
            secret_values=list(env.values()),
        )

        self.assertEqual(provider, "Mistral")
        self.assertEqual(post.call_count, 3)
        self.assertIn("OpenRouter: HTTP 429", attempts)
        self.assertIn("SambaNova: HTTP 503", attempts)
        self.assertEqual(len([line for line in diagnosis.splitlines() if line.startswith("- ")]), 3)
        self.assertNotIn("mistral-test-secret", diagnosis)

    def test_offline_summary_extracts_stage_exception_ffmpeg_and_compliance(self):
        log_text = "\n".join((
            "Stage 6/10: starting",
            "Traceback (most recent call last):",
            "RuntimeError: Final mux failed",
            "Error while filtering: Invalid data found when processing input",
        ))
        director_report = {
            "compliance_summary": {
                "fail_count": 2,
                "blockers": ["§53_thumbnail_promise", "§55_cta"],
            }
        }

        summary = diagnostics.extract_offline_summary(
            "failure",
            "Example topic",
            "factory/config.yaml",
            log_text,
            director_report,
        )

        self.assertIn("Last active stage: 6 (Assembly)", summary)
        self.assertIn("RuntimeError: Final mux failed", summary)
        self.assertIn("Error while filtering", summary)
        self.assertIn("compliance failure count: 2", summary)
        self.assertIn("§53_thumbnail_promise", summary)
        self.assertIn("§55_cta", summary)


if __name__ == "__main__":
    unittest.main()
