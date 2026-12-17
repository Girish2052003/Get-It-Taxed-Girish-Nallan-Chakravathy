"""Controlled public-catalog HTTP boundaries, not live model acceptance."""
from __future__ import annotations

import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import httpx

from getittaxed.config import DEFAULTS, ConfigurationError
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

    def authenticated_manager(self):
        manager = LocalModelManager(self.manager.directory.parent / "authenticated", lambda: self.settings,
                                    release_metadata_token="synthetic-ci-token-never-persist")
        manager.state["job"] = {"state": "running", "progress": {}}
        self.addCleanup(manager.close)
        return manager

    def test_selected_archive_is_durable_before_failed_admission_without_response_secrets(self):
        manager = self.authenticated_manager()
        secret = "synthetic-ci-token-never-persist"
        archive_url = "https://github.com/ollama/ollama/releases/download/v9.9.9/ollama-windows-arm64.zip"
        release = {"id": 71, "tag_name": "v9.9.9", "body": secret, "headers": {"Authorization": secret},
                   "assets": [{"id": 72, "name": "ollama-windows-arm64.zip", "digest": "sha256:" + "a" * 64,
                               "browser_download_url": archive_url, "label": secret, "uploader": {"token": secret}}]}
        expected = {"release_tag": "v9.9.9", "release_id": 71, "asset_id": 72,
                    "archive_url": archive_url, "archive_sha256": "a" * 64,
                    "architecture": "arm64", "platform": "win-arm64"}
        self.responses([httpx.Response(200, json=release)])
        before_download, events = [], []
        manager.emit = events.append

        def reject(_):
            before_download.append(json.loads(manager.path.read_text(encoding="utf-8")))
            manager._progress("Synthetic native-file admission", checked_files=1)
            raise LocalModelError("Synthetic incompatible runtime component")

        with patch("getittaxed.local_models.architecture_info", return_value={"system": "Windows", "native_arch": "arm64"}), \
                patch.object(manager, "_download_runtime", side_effect=reject):
            manager.dispatch("models.local.runtime.install", {})
            manager.thread.join(timeout=3)
        self.assertFalse(manager.thread.is_alive())
        self.assertEqual(len(before_download), 1)
        self.assertEqual(before_download[0]["job"]["runtime_selection"], expected)
        self.assertIsNone(before_download[0]["runtime"])
        state = manager.status(probe=False)
        self.assertEqual(state["job"]["state"], "failed")
        self.assertEqual(state["job"]["error_type"], "LocalModelError")
        self.assertEqual(state["job"]["runtime_selection"], expected)
        self.assertEqual(state["job"]["progress"]["message"], "Synthetic native-file admission")
        self.assertIsNone(state["runtime"])
        reopened = LocalModelManager(manager.directory.parent, lambda: self.settings)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.status(probe=False)["job"]["runtime_selection"], expected)
        self.assertEqual(self.requests[0].headers["Authorization"], "Bearer " + secret)
        for value in (json.dumps(state), json.dumps(events), manager.path.read_text(encoding="utf-8")):
            self.assertNotIn(secret, value)
            self.assertNotIn("uploader", value)
            self.assertNotIn("Authorization", value)

    def test_new_official_job_does_not_inherit_the_previous_selected_archive(self):
        archive_url = "https://github.com/ollama/ollama/releases/download/v9.9.9/ollama-windows-arm64.zip"
        release = {"tag_name": "v9.9.9", "assets": [{"name": "ollama-windows-arm64.zip",
                   "digest": "sha256:" + "a" * 64, "browser_download_url": archive_url}]}
        self.responses([httpx.Response(200, json=release), httpx.Response(200, json=self.release)])
        with patch("getittaxed.local_models.architecture_info", return_value={"system": "Windows", "native_arch": "arm64"}), \
                patch.object(self.manager, "_download_runtime", side_effect=LocalModelError("Synthetic admission rejection")) as download:
            first = self.manager.dispatch("models.local.runtime.install", {})
            self.manager.thread.join(timeout=3)
            self.assertFalse(self.manager.thread.is_alive())
            self.assertEqual(self.manager.state["job"]["runtime_selection"]["archive_url"], archive_url)
            second = self.manager.dispatch("models.local.runtime.install", {})
            self.manager.thread.join(timeout=3)
        self.assertFalse(self.manager.thread.is_alive())
        self.assertNotEqual(first["job_id"], second["job_id"])
        self.assertEqual(download.call_count, 1)
        self.assertEqual(self.manager.state["job"]["state"], "failed")
        self.assertNotIn("runtime_selection", self.manager.state["job"])
        self.assertNotIn("runtime_selection", json.loads(self.manager.path.read_text(encoding="utf-8"))["job"])

    def test_native_probe_failure_receipts_keep_selection_without_claiming_installation(self):
        from scripts import verify_managed_runtime, verify_managed_runtime_posix
        for module, system, architecture, filename in (
            (verify_managed_runtime, "Windows", "arm64", "ollama-windows-arm64.zip"),
            (verify_managed_runtime_posix, "Linux", "x64", "ollama-linux-amd64.tar.zst"),
        ):
            platform = ("win-" if system == "Windows" else "linux-") + architecture
            observed = {"system": system, "native_arch": architecture, "process_arch": architecture,
                        "emulated": False, "native_platform": platform, "process_platform": platform}
            if system == "Linux":
                observed.update(emulated=None, source="Controlled failure fixture; running process ELF")
            archive_url = "https://github.com/ollama/ollama/releases/download/v9.9.9/" + filename
            release = {"id": 71, "tag_name": "v9.9.9", "assets": [{"id": 72, "name": filename,
                       "digest": "sha256:" + "a" * 64, "browser_download_url": archive_url}]}
            self.responses([httpx.Response(200, json=release)])
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as temporary, \
                    patch.object(module, "architecture_info", return_value=observed), \
                    patch("getittaxed.local_models.architecture_info", return_value=observed), \
                    patch.object(LocalModelManager, "_download_runtime", side_effect=LocalModelError("Synthetic admission rejection")), \
                    redirect_stdout(io.StringIO()) as output:
                directory = Path(temporary)
                result = module.verify(directory / "data", directory / "receipt.json", 120,
                                       release_metadata_token="synthetic-ci-token-never-persist")
                self.assertFalse(result["passed"])
                self.assertFalse(result["inference_tested"])
                self.assertEqual(result["inference_requests"], 0)
                selected = result["failed_job"]["runtime_selection"]
                self.assertEqual(selected["archive_url"], archive_url)
                self.assertEqual(selected["archive_sha256"], "a" * 64)
                self.assertEqual(selected["platform"], platform)
                self.assertEqual(selected["release_id"], 71)
                self.assertEqual(selected["asset_id"], 72)
                receipt = json.loads((directory / "receipt.json").read_text(encoding="utf-8"))
                self.assertEqual(receipt["failed_job"]["runtime_selection"], selected)
                self.assertNotIn("runtime", receipt)
                self.assertNotIn("synthetic-ci-token", json.dumps(receipt) + output.getvalue())
                self.assertFalse((directory / "data").exists())

    def test_explicit_metadata_token_never_reaches_archives_redirects_or_local_server(self):
        payload = b"synthetic publisher-bound archive bytes"
        self.responses([httpx.Response(200, json=self.release),
                        httpx.Response(302, headers={"Location": "https://release-assets.githubusercontent.com/fixture"}),
                        httpx.Response(200, content=payload), httpx.Response(200, json={"version": "fixture"})])
        manager = self.authenticated_manager()
        _, receipt = manager._official_catalog()
        archive = manager.directory / "download.bin"
        manager._download("https://github.com/ollama/ollama/releases/download/v9/fixture", archive,
                          hashlib.sha256(payload).hexdigest())
        manager._http("GET", "/api/version")
        self.assertEqual(self.requests[0].headers["Authorization"], "Bearer synthetic-ci-token-never-persist")
        self.assertEqual(str(self.requests[0].url), "https://api.github.com/repos/ollama/ollama/releases/latest")
        self.assertTrue(all("authorization" not in request.headers for request in self.requests[1:]))
        self.assertEqual(archive.read_bytes(), payload)
        self.assertEqual(receipt["authentication"], "explicit scoped metadata token")
        self.assertNotIn("synthetic-ci-token", json.dumps(manager.state))
        self.assertNotIn("synthetic-ci-token", manager.path.read_text(encoding="utf-8"))

    def test_authenticated_metadata_redirect_is_not_followed_and_other_url_cannot_receive_token(self):
        manager = self.authenticated_manager()
        self.responses([httpx.Response(302, headers={"Location": "https://untrusted.invalid/collect"})])
        with self.assertRaisesRegex(LocalModelError, "HTTP 302"):
            manager._official_catalog()
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.client_settings[0]["follow_redirects"])
        for url in ("http://api.github.com/repos/ollama/ollama/releases/latest",
                    "https://api.github.com/repos/other/project/releases/latest",
                    "https://api.github.com.evil.invalid/repos/ollama/ollama/releases/latest"):
            with self.subTest(url=url), patch("getittaxed.local_models._OFFICIAL_RELEASE_URL", url):
                with self.assertRaisesRegex((LocalModelError, ConfigurationError),
                                            "HTTPS" if url.startswith("http:") else "different origin or request path"):
                    manager._official_catalog()
        self.assertEqual(len(self.requests), 1)

    def test_application_does_not_read_ci_token_environment_or_accept_header_injection(self):
        self.responses([httpx.Response(200, json=self.release)])
        with patch.dict(os.environ, {"GETITTAXED_TEST_GITHUB_TOKEN": "synthetic-ci-token"}):
            manager = LocalModelManager(self.manager.directory.parent / "ordinary", lambda: self.settings)
            self.addCleanup(manager.close)
            manager._official_catalog()
        self.assertNotIn("authorization", self.requests[0].headers)
        for token in ("with space", "line\r\nbreak", "", 42):
            with self.subTest(type=type(token).__name__), self.assertRaisesRegex(LocalModelError, "single-line token"):
                LocalModelManager(self.manager.directory.parent / "invalid", lambda: self.settings, release_metadata_token=token)

    def test_both_native_gate_entrypoints_consume_ci_token_before_any_child_or_setting_write(self):
        from scripts import verify_managed_runtime, verify_managed_runtime_posix
        for module, compatibility, paired in (
                (verify_managed_runtime, False, False), (verify_managed_runtime, False, True),
                (verify_managed_runtime, True, False), (verify_managed_runtime_posix, False, False)):
            def observed_verify(*_, **kwargs):
                self.assertNotIn("GETITTAXED_TEST_GITHUB_TOKEN", os.environ)
                expected = {"release_metadata_token": "synthetic-ci-token"}
                if module is verify_managed_runtime:
                    expected["allow_wow64_controller"] = compatibility
                    expected["paired_control"] = paired
                self.assertEqual(kwargs, expected)
                return {"passed": True, "boundary_fixture": True}
            arguments = ["gate", "--data-dir", "unused-data", "--evidence", "unused-receipt"]
            if compatibility:
                arguments.append("--allow-wow64-controller")
            if paired:
                arguments.append("--paired-control")
            with self.subTest(module=module.__name__, compatibility=compatibility, paired=paired), patch.dict(os.environ, {"GETITTAXED_TEST_GITHUB_TOKEN": "synthetic-ci-token"}), \
                    patch.object(module, "verify", side_effect=observed_verify), \
                    patch.object(sys, "argv", arguments), \
                    redirect_stdout(io.StringIO()) as output:
                self.assertEqual(module.main(), 0)
                self.assertNotIn("synthetic-ci-token", output.getvalue())


if __name__ == "__main__":
    unittest.main()
