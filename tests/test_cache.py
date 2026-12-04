import tempfile
import time
import unittest
from pathlib import Path

from factory.cache import cached_provider_text, cached_query_json


class CacheTests(unittest.TestCase):
    def test_provider_response_cache_avoids_repeated_call(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = []

            def provider():
                calls.append("called")
                return '{"answer": "hello"}'

            first = cached_provider_text(
                "test-provider",
                "model-a",
                "system",
                "prompt",
                provider,
                cache_dir=directory,
            )
            second = cached_provider_text(
                "test-provider",
                "model-a",
                "system",
                "prompt",
                provider,
                cache_dir=directory,
            )
            self.assertEqual(first, second)
            self.assertEqual(calls, ["called"])

    def test_query_cache_expiry_calls_provider_again(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = []

            def provider():
                calls.append("called")
                return [{"id": len(calls)}]

            cached_query_json("source", "query", provider, cache_dir=directory)
            self.assertEqual(cached_query_json("source", "query", provider, cache_dir=directory), [{"id": 1}])
            self.assertEqual(calls, ["called"])

            cache_file = next((Path(directory) / "queries").glob("*.json"))
            cache_file.write_text(
                '{"created_at": %s, "results": [{"id": 1}]}' % (time.time() - 90000),
                encoding="utf-8",
            )
            self.assertEqual(
                cached_query_json("source", "query", provider, cache_dir=directory),
                [{"id": 2}],
            )
            self.assertEqual(calls, ["called", "called"])


if __name__ == "__main__":
    unittest.main()
