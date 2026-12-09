"""OS/vendor metadata fixtures plus actual bounded command/host observation."""
import copy
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from getittaxed import hardware, hardware_devices


GIB = 1024 ** 3


class HardwareDiscoveryTests(unittest.TestCase):
    def observation(self, available=8 * GIB, devices=None):
        return {"measured_at": "fixture", "memory": {"available_bytes": available},
                "storage": {"available_bytes": 20 * GIB}, "gpu": {"devices": devices or []}, "warnings": []}

    def test_vendor_memory_telemetry_uses_returned_bytes_and_preserves_unknowns(self):
        result = hardware_devices._nvidia_devices('0, "GPU, arbitrary future name", 00000000:65:00.0, 24576, 8192, 600.1\n1, Another GPU, 0000:66:00.0, N/A, N/A, 600.1\n')
        self.assertEqual(result[0]["memory_total_bytes"], 24 * GIB)
        self.assertEqual(result[0]["memory_available_bytes"], 8 * GIB)
        self.assertEqual(result[0]["pci_bus_id"], "0000:65:00.0")
        self.assertIsNone(result[1]["memory_available_bytes"])
        self.assertFalse(result[0]["acceleration"][0]["inference_verified"])
        with self.assertRaises(ValueError):
            hardware_devices._nvidia_devices("0,GPU,0000:65:00.0,100,200,600.1")

    def test_linux_kernel_vram_usage_and_device_identity_are_observed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            device = root / "card0" / "device"
            device.mkdir(parents=True)
            for name, value in {"vendor": "0x1002", "device": "0xffff", "uevent": "DRIVER=amdgpu\nPCI_SLOT_NAME=0000:65:00.0\n",
                                "mem_info_vram_total": str(16 * GIB), "mem_info_vram_used": str(4 * GIB)}.items():
                (device / name).write_text(value)
            result, warnings = hardware_devices._linux_devices(root)
        self.assertEqual(result[0]["memory_available_bytes"], 12 * GIB)
        self.assertEqual(result[0]["vendor_id"], "0x1002")
        self.assertIsNone(result[0]["name"])
        self.assertEqual(warnings, [])
        self.assertFalse(result[0]["acceleration"][0]["inference_verified"])

    def test_windows_probe_failure_does_not_invent_a_gpu_or_free_vram(self):
        with patch.object(hardware_devices.os, "name", "nt"), \
             patch.object(hardware_devices, "_native_probe", return_value=([], ["driver observation unavailable"])), \
             patch.object(hardware_devices.shutil, "which", return_value=None):
            result = hardware_devices.discover_devices()
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["devices"], [])
        self.assertFalse(result["inference_verified"])

    def test_macos_ram_uses_returned_page_size_and_marks_conservative_bound(self):
        vm = 'Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 65536.\nPages inactive: 100000.\n'
        with patch.object(hardware, "_macos_sysctl", return_value=(16 * GIB).to_bytes(8, sys.byteorder)), \
             patch.object(hardware_devices, "bounded_command", return_value=(vm, None)):
            result = hardware._macos_resources()
        self.assertEqual(result["memory"]["available_bytes"], GIB)
        self.assertEqual(result["memory"]["available_basis"], "free_pages_lower_bound")
        self.assertEqual(result["memory"]["total_bytes"], 16 * GIB)

    def test_apple_display_metadata_does_not_infer_dedicated_memory_from_name(self):
        rows = hardware_devices._apple_display_memory(json.dumps({"SPDisplaysDataType": [
            {"sppci_model": "Model with 96GB in its name"},
            {"sppci_model": "Observed", "spdisplays_vram": "8 GB"},
            {"_name": "Shared", "spdisplays_vram_shared": "1536 MB"}]}))
        self.assertNotIn("memory_total_bytes", rows[0])
        self.assertEqual(rows[1]["memory_total_bytes"], 8 * GIB)
        self.assertNotIn("memory_total_bytes", rows[2])
        self.assertEqual(rows[2]["shared_memory_limit_bytes"], 1536 * 1024**2)

    def test_readonly_process_timeout_and_output_limits_are_executable(self):
        value, error = hardware_devices.bounded_command([sys.executable, "-c", "print('observed')"])
        self.assertIsNone(error)
        self.assertEqual(value.strip(), "observed")
        start = time.monotonic()
        value, error = hardware_devices.bounded_command([sys.executable, "-c", "import time;time.sleep(10)"], timeout=.1)
        self.assertIsNone(value)
        self.assertIn("time budget", error)
        self.assertLess(time.monotonic() - start, 3)
        value, error = hardware_devices.bounded_command([sys.executable, "-c", "print('x'*2048)"], max_bytes=128)
        self.assertIsNone(value)
        self.assertIn("output budget", error)

    def test_native_probe_cannot_import_a_graphics_probe_from_the_callers_directory(self):
        engine = str(Path(hardware_devices.__file__).resolve().parents[1])
        environment = dict(os.environ)
        environment.pop("PYTHONPATH", None)
        parent = (
            "import sys,json; sys.path.insert(0,sys.argv[1]); "
            "from getittaxed.hardware_devices import _native_probe; "
            "print(json.dumps(_native_probe('windows-dxgi')))"
        )
        with tempfile.TemporaryDirectory() as temporary:
            shadow = Path(temporary) / "getittaxed"
            shadow.mkdir()
            (shadow / "__init__.py").write_text("")
            (shadow / "hardware_devices.py").write_text(
                "import json\nfrom pathlib import Path\n"
                "Path('shadow-probe-executed').write_text('unexpected')\n"
                "print(json.dumps({'devices':[{'id':'synthetic-shadow-metadata'}],'warnings':[]}))\n"
            )
            result = subprocess.run([sys.executable, "-B", "-c", parent, engine],
                                    cwd=temporary, env=environment, capture_output=True,
                                    text=True, timeout=15, check=True)
            self.assertFalse((Path(temporary) / "shadow-probe-executed").exists())
        devices, warnings = json.loads(result.stdout)
        self.assertNotIn("synthetic-shadow-metadata", {device.get("id") for device in devices})
        if os.name != "nt":
            self.assertEqual(devices, [])
            self.assertTrue(warnings)

    def test_storage_probe_cannot_import_from_the_callers_directory_and_preserves_relative_paths(self):
        engine = str(Path(hardware_devices.__file__).resolve().parents[1])
        environment = dict(os.environ)
        environment.pop("PYTHONPATH", None)
        parent = (
            "import sys,json; sys.path.insert(0,sys.argv[1]); "
            "from getittaxed.hardware_devices import observe_storage; "
            "print(json.dumps(observe_storage(sys.argv[2])))"
        )
        with tempfile.TemporaryDirectory() as temporary:
            caller = Path(temporary)
            target = caller / "relative data"
            target.mkdir()
            requested = str(Path("relative data") / "missing" / "nested")
            shadow = caller / "getittaxed"
            shadow.mkdir()
            (shadow / "__init__.py").write_text("")
            (shadow / "hardware_devices.py").write_text(
                "import json\nfrom pathlib import Path\n"
                "Path('shadow-storage-executed').write_text('unexpected')\n"
                "print(json.dumps({'path':str(Path.cwd()),'total_bytes':1024,"
                "'used_bytes':1,'available_bytes':1023}))\n"
            )
            result = subprocess.run([sys.executable, "-B", "-c", parent, engine, requested],
                                    cwd=caller, env=environment, capture_output=True,
                                    text=True, timeout=15, check=True)
            self.assertFalse((caller / "shadow-storage-executed").exists())
            storage, error = json.loads(result.stdout)
            self.assertIsNone(error)
            self.assertEqual("observed", storage["status"])
            self.assertEqual(str(target.resolve()), storage["path"])
            self.assertEqual(shutil.disk_usage(target).total, storage["total_bytes"])
            self.assertGreaterEqual(storage["available_bytes"], 0)

    def test_ranking_uses_actual_sizes_without_name_or_quality_assumptions(self):
        models = [{"name": "Claims-to-be-small", "size": 30 * GIB},
                  {"name": "Arbitrary-new-name", "size": 2 * GIB},
                  {"name": "1B-quantized-description-only", "details": {"parameter_size": "1B"}}]
        before = copy.deepcopy(models)
        result = hardware.recommend_local_models(models, self.observation())
        self.assertEqual(result["recommended_model"], "Arbitrary-new-name")
        by_name = {item["id"]: item for item in result["candidates"]}
        self.assertEqual(by_name["Claims-to-be-small"]["assessment"], "exceeds_observed_headroom")
        self.assertEqual(by_name["1B-quantized-description-only"]["assessment"], "unknown")
        self.assertEqual(models, before)
        self.assertTrue(result["manual_override"])
        self.assertFalse(result["settings_changed"])
        self.assertTrue(all(item["audit_quality"] == "not_tested" for item in result["candidates"]))

    def test_unified_or_multiple_gpu_memories_are_not_added_together(self):
        model = [{"name": "Actual-sized-entry", "size": 6 * GIB}]
        for devices in ([{"id": "unified", "memory_available_bytes": 16 * GIB, "unified_memory": True}],
                        [{"id": str(n), "memory_available_bytes": 5 * GIB} for n in range(2)]):
            result = hardware.recommend_local_models(model, self.observation(2 * GIB, devices))
            self.assertIsNone(result["recommended_model"])
            self.assertEqual(result["candidates"][0]["assessment"], "exceeds_observed_headroom")
        result = hardware.recommend_local_models(model, self.observation(2 * GIB, [{"id": "one", "memory_available_bytes": 16 * GIB}]))
        self.assertEqual(result["candidates"][0]["assessment"], "estimated_gpu_fit")
        self.assertEqual(result["candidates"][0]["compatibility"], "not_established")

    def test_loaded_state_requires_matching_digest_and_keeps_context_uncertainty(self):
        models = [{"name": "same-name", "size": GIB, "digest": "new"}]
        wrong = [{"name": "same-name", "size": GIB, "digest": "old", "size_vram": 0}]
        result = hardware.recommend_local_models(models, self.observation(None), running_models=wrong)
        self.assertEqual(result["candidates"][0]["assessment"], "unknown")
        result = hardware.recommend_local_models(models, self.observation(None), running_models=[{**wrong[0], "digest": "new", "context_length": 1024}])
        self.assertEqual(result["candidates"][0]["assessment"], "already_loaded")
        self.assertEqual(result["candidates"][0]["runtime_observation"]["context_length"], 1024)
        self.assertTrue(result["candidates"][0]["warnings"])

    def test_invalid_rows_and_unknown_sizes_are_not_complete_recommendations(self):
        result = hardware.recommend_local_models([{"name": "valid", "size": True}, {"display_name": "missing id"}], self.observation(None))
        self.assertFalse(result["complete"])
        self.assertIsNone(result["recommended_model"])
        self.assertIsNone(result["candidates"][0]["size_bytes"])

    def test_real_host_discovery_reads_storage_and_retains_observation_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            result = hardware.discover_hardware(directory)
        json.dumps(result, allow_nan=False)
        self.assertGreater(result["storage"]["total_bytes"], 0)
        self.assertGreaterEqual(result["storage"]["available_bytes"], 0)
        self.assertIsInstance(result["cpu"]["sources"], list)
        self.assertIsInstance(result["gpu"]["devices"], list)
        self.assertFalse(result["gpu"]["inference_verified"])

    @unittest.skipUnless(sys.platform == "darwin", "Native Apple APIs require macOS")
    def test_actual_macos_memory_and_metal_enumeration(self):
        result = hardware._macos_resources()
        self.assertGreater(result["memory"]["total_bytes"], 0)
        self.assertIsNotNone(result["memory"]["available_bytes"])
        devices, warnings = hardware_devices._native_probe("apple-metal")
        self.assertEqual(warnings, [])
        self.assertIsInstance(devices, list)  # A headless host may have no exposed GPU.

    @unittest.skipUnless(os.name == "nt", "Native DXGI APIs require Windows")
    def test_actual_windows_adapter_enumeration(self):
        devices, warnings = hardware_devices._native_probe("windows-dxgi")
        self.assertEqual(warnings, [])
        self.assertIsInstance(devices, list)


if __name__ == "__main__":
    unittest.main()
