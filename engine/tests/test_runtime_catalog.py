"""Controlled public-catalog HTTP boundaries, not live model acceptance."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from getittaxed.config import DEFAULTS
from getittaxed.local_models import LocalModelError, LocalModelManager, ProvisioningCancelled, _catalog_retry_delay


class RuntimeCatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.settings = {**copy.deepcopy(DEFAULTS), "network_mode": "online"}
        self.manager = LocalModelManager(Path(temporary.name), lambda: self.settings)
        self.addCleanup(self.manager.close)
        self.manager.state["job"] = {"state": "running", "progress": {}}
        self.release = {"tag_name": "v9.9.9", "assets": []}
        self.original_client = httpx.Client
        self.requests, self.client_settings, self.waits = [], [], []
        self.wait = patch.object(self.manager.cancelled, "wait", side_effect=self.waits.append)
        self.wait.start()
        self.addCleanup(self.wait.stop)

    def responses(self, responses):
        responses = iter(responses)
        def handle(request):
            self.requests.append(request)
            value = next(responses)
            if isinstance(value, Exception):
                raise value
            return value
        def client(**kwargs):
            self.client_settings.append(kwargs)
            return self.original_client(**kwargs, transport=httpx.MockTransport(handle))
        boundary = patch("getittaxed.local_models.httpx.Client", side_effect=client)
        boundary.start()
        self.addCleanup(boundary.stop)

    def test_transient_http_errors_retry_serially_with_safe_recorded_attempts(self):
        self.responses([httpx.Response(503, text="synthetic-body-must-not-be-logged"),
                        httpx.Response(502), httpx.Response(200, json=self.release)])
        release, receipt = self.manager._official_catalog()
        self.assertEqual(release, self.release)
        self.assertEqual([row["http_status"] for row in receipt["attempts"]], [503, 502, 200])
        self.assertEqual(self.waits, [1, 2])
        self.assertTrue(all(item["trust_env"] is False and item["follow_redirects"] is False for item in self.client_settings))
        self.assertTrue(all(str(request.url) == receipt["url"] and "authorization" not in request.headers for request in self.requests))
        self.assertNotIn("synthetic-body-must-not-be-logged", json.dumps(self.manager.state))
        self.assertEqual(receipt["attempts"][-1]["outcome"], "accepted")

    def test_permanent_or_redirect_status_is_not_retried_or_followed(self):
        for status in (301, 401, 403, 404):
            with self.subTest(status=status):
                before = len(self.requests)
                self.responses([httpx.Response(status, json={"message": "Permission denied"},
                                                headers={"Location": "https://untrusted.invalid/runtime"})])
                with self.assertRaisesRegex(LocalModelError, "HTTP " + str(status)):
                    self.manager._official_catalog()
                self.assertEqual(len(self.requests), before + 1)
        self.assertEqual(self.waits, [])

    def test_retry_exhaustion_preserves_all_failed_http_attempts(self):
        self.responses([httpx.Response(503) for _ in range(3)])
        with self.assertRaisesRegex(LocalModelError, "HTTP 503 on attempt 3"):
            self.manager._official_catalog()
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.waits, [1, 2])
        progress = self.manager.state["job"]["progress"]
        self.assertEqual([row["http_status"] for row in progress["release_lookup_attempts"]], [503, 503, 503])
        self.assertIsNone(self.manager.state["runtime"])

    def test_transport_failure_can_retry_without_exposing_exception_text(self):
        self.responses([httpx.ConnectError("synthetic-private-exception-text"), httpx.Response(200, json=self.release)])
        _, receipt = self.manager._official_catalog()
        self.assertEqual(receipt["attempts"][0]["error_type"], "ConnectError")
        self.assertEqual(self.waits, [1])
        self.assertNotIn("synthetic-private-exception-text", json.dumps(self.manager.state))

    def test_rate_limit_retry_after_is_honored_without_early_retry(self):
        self.responses([httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200, json=self.release)])
        _, receipt = self.manager._official_catalog()
        self.assertEqual(self.waits, [3])
        self.assertEqual(receipt["attempts"][0]["retry_after_seconds"], 3)

    def test_rate_reset_outside_budget_fails_without_ignoring_the_wait(self):
        self.responses([httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "2000"})])
        with patch("getittaxed.local_models.time.time", return_value=1000):
            with self.assertRaisesRegex(LocalModelError, "required retry delay exceeds"):
                self.manager._official_catalog()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.waits, [])
        self.assertEqual(self.manager.state["job"]["progress"]["release_lookup_attempts"][0]["retry_after_seconds"], 1000)
        self.assertEqual(_catalog_retry_delay(429, httpx.Headers(), b"", 1), 60)
        self.assertEqual(_catalog_retry_delay(403, httpx.Headers(), b'{"message":"API rate limit exceeded"}', 1), 60)

    def test_cancellation_during_backoff_prevents_the_next_request(self):
        self.responses([httpx.Response(503), httpx.Response(200, json=self.release)])
        def cancel(_):
            self.manager.cancelled.set()
            return True
        with patch.object(self.manager.cancelled, "wait", side_effect=cancel):
            with self.assertRaises(ProvisioningCancelled):
                self.manager._official_catalog()
        self.assertEqual(len(self.requests), 1)

    def test_slow_small_chunks_reach_the_deadline_without_aggregation(self):
        clock = {"value": 0, "chunks": 0}
        class DripStream(httpx.SyncByteStream):
            def __iter__(self):
                for _ in range(100):
                    clock["value"] += 5
                    clock["chunks"] += 1
                    yield b" " * 1024
        self.responses([httpx.Response(200, stream=DripStream())])
        with patch("getittaxed.local_models.time.monotonic", side_effect=lambda: clock["value"]):
            with self.assertRaisesRegex(LocalModelError, "90-second budget"):
                self.manager._official_catalog()
        self.assertEqual(clock, {"value": 90, "chunks": 18})
        self.assertEqual(len(self.requests), 1)

    def test_cancel_after_small_received_chunk_does_not_wait_for_a_large_buffer(self):
        manager, observed = self.manager, []
        class CancelStream(httpx.SyncByteStream):
            def __iter__(self):
                observed.append(1)
                yield b"{"
                manager.cancelled.set()
                observed.append(2)
                yield b"}"
                raise AssertionError("Cancellation was hidden by response buffering.")
        self.responses([httpx.Response(200, stream=CancelStream())])
        with self.assertRaises(ProvisioningCancelled):
            self.manager._official_catalog()
        self.assertEqual(observed, [1, 2])

    def test_changed_network_policy_is_checked_before_any_retry(self):
        self.responses([httpx.Response(503), httpx.Response(200, json=self.release)])
        def offline(_):
            self.settings["network_mode"] = "offline"
            return False
        with patch.object(self.manager.cancelled, "wait", side_effect=offline):
            with self.assertRaisesRegex(LocalModelError, "Online mode is required"):
                self.manager._official_catalog()
        self.assertEqual(len(self.requests), 1)

    def test_response_body_and_declared_size_have_independent_bounds(self):
        for response in (
            httpx.Response(200, content=b"{}", headers={"content-length": str(4 * 1024**2 + 1)}),
            httpx.Response(200, stream=httpx.ByteStream(b"x" * (4 * 1024**2 + 1))),
        ):
            with self.subTest(headers=dict(response.headers)):
                before = len(self.requests)
                self.responses([response])
                with self.assertRaisesRegex(LocalModelError, "4 MiB"):
                    self.manager._official_catalog()
                self.assertEqual(len(self.requests), before + 1)
        self.assertEqual(self.waits, [])

    def test_successful_http_with_invalid_json_cannot_install_or_retry(self):
        self.responses([httpx.Response(200, text="not a release")])
        with self.assertRaisesRegex(LocalModelError, "HTTP 200 returned invalid JSON"):
            self.manager._official_catalog()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.waits, [])
        self.assertIsNone(self.manager.state["runtime"])

    def test_recovered_catalogue_still_requires_the_publisher_asset_checksum(self):
        release = {"tag_name": "v9.9.9", "assets": [{"name": "ollama-windows-arm64.zip", "digest": "untrusted",
                   "browser_download_url": "https://github.com/ollama/ollama/releases/download/v9.9.9/ollama-windows-arm64.zip"}]}
        self.responses([httpx.Response(503), httpx.Response(200, json=release)])
        with patch("getittaxed.local_models.architecture_info", return_value={"system": "Windows", "native_arch": "arm64"}), \
             patch.object(self.manager, "_download_runtime") as download:
            with self.assertRaisesRegex(LocalModelError, "checksum|SHA-256"):
                self.manager._official_runtime({})
            download.assert_not_called()
        self.assertEqual(len(self.requests), 2)


if __name__ == "__main__":
    unittest.main()
