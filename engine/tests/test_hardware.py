"""Measured resources and conservative, non-mutating worker advice."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed import hardware


GIB = 1024 ** 3


class HardwareTests(unittest.TestCase):
    def readings(self, cores=8, available=6 * GIB):
        return {
            "cpu": {"logical_count": cores, "affinity_count": cores, "quota_cores": None,
                    "available_cores": cores, "sources": ["test observation"]},
            "memory": {"total_bytes": 16 * GIB, "available_bytes": available,
                       "host_total_bytes": 16 * GIB, "host_available_bytes": available,
                       "limit_bytes": None, "sources": ["test observation"]},
            "warnings": [],
        }

    def test_available_memory_limits_workers_and_keeps_user_choice(self):
        settings = {"max_workers": 12, "profiles": [{"id": "office"}]}
        before = copy.deepcopy(settings)
        with patch.object(hardware, "_measure_resources", return_value=self.readings()):
            result = hardware.recommend_workers(settings)
        self.assertEqual(5, result["recommended_workers"])
        self.assertEqual({"cpu_workers": 8, "memory_workers": 5}, result["bounds"])
        self.assertEqual(12, result["current_workers"])
        self.assertEqual(before, settings)
        self.assertEqual("not_measured", result["gpu"]["status"])
        self.assertTrue(result["reasons"])

    def test_unknown_memory_does_not_invent_available_capacity(self):
        with patch.object(hardware, "_measure_resources", return_value=self.readings(32, None)):
            result = hardware.recommend_workers()
        self.assertEqual(1, result["recommended_workers"])
        self.assertIsNone(result["memory"]["available_bytes"])
        self.assertIsNone(result["bounds"]["memory_workers"])
        self.assertTrue(any("unknown" in item.lower() for item in result["warnings"]))

    def test_unknown_cpu_and_low_memory_have_explicit_bounds(self):
        for cores, available, memory_bound in ((None, 8 * GIB, 7), (0.5, 800 * 1024 ** 2, 0)):
            with self.subTest(cores=cores):
                with patch.object(hardware, "_measure_resources", return_value=self.readings(cores, available)):
                    result = hardware.recommend_workers({"max_workers": True})
                self.assertEqual(1, result["recommended_workers"])
                self.assertIsNone(result["current_workers"])
                self.assertEqual(memory_bound, result["bounds"]["memory_workers"])
                self.assertTrue(result["warnings"])

    def make_proc(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        proc = root / "proc"
        (proc / "self").mkdir(parents=True)
        (proc / "meminfo").write_text("MemTotal:       16777216 kB\nMemAvailable:    12582912 kB\n", encoding="ascii")
        return root, proc

    def test_linux_v2_parent_pressure_and_fractional_cpu_quota_are_real_bounds(self):
        root, proc = self.make_proc()
        mount = root / "cgroup"
        leaf = mount / "tenant" / "job"
        leaf.mkdir(parents=True)
        (proc / "self" / "cgroup").write_text("0::/tenant/job\n", encoding="ascii")
        (proc / "self" / "mountinfo").write_text(f"29 23 0:26 / {mount} rw - cgroup2 cgroup rw\n", encoding="ascii")
        (leaf / "cpu.max").write_text("250000 100000\n", encoding="ascii")
        (leaf.parent / "cpu.max").write_text("150000 100000\n", encoding="ascii")
        (mount / "cpu.max").write_text("max 100000\n", encoding="ascii")
        (leaf / "cpuset.cpus.effective").write_text("0-3,8-11\n", encoding="ascii")
        (leaf / "memory.max").write_text(str(8 * GIB), encoding="ascii")
        (leaf / "memory.current").write_text(str(2 * GIB), encoding="ascii")
        (leaf.parent / "memory.max").write_text(str(10 * GIB), encoding="ascii")
        (leaf.parent / "memory.current").write_text(str(9 * GIB), encoding="ascii")
        (mount / "memory.max").write_text("max\n", encoding="ascii")
        result = hardware._linux_resources(proc)
        self.assertEqual(1.5, result["cpu"]["quota_cores"])
        self.assertEqual(8, result["cpu"]["cpuset_count"])
        self.assertEqual(8 * GIB, result["memory"]["total_bytes"])
        self.assertEqual(GIB, result["memory"]["available_bytes"])
        self.assertEqual(16 * GIB, result["memory"]["host_total_bytes"])
        self.assertEqual(12 * GIB, result["memory"]["host_available_bytes"])
        self.assertEqual(8 * GIB, result["memory"]["limit_bytes"])

    def test_linux_v1_combined_controller_and_unlimited_sentinel(self):
        root, proc = self.make_proc()
        cpu = root / "cpu"
        memory = root / "memory"
        (cpu / "job").mkdir(parents=True)
        (memory / "job").mkdir(parents=True)
        (proc / "self" / "cgroup").write_text("4:cpu,cpuacct:/job\n5:memory:/job\n", encoding="ascii")
        (proc / "self" / "mountinfo").write_text(
            f"29 23 0:26 / {cpu} rw - cgroup cgroup rw,cpu,cpuacct\n"
            f"30 23 0:27 / {memory} rw - cgroup cgroup rw,memory\n", encoding="ascii")
        (cpu / "job" / "cpu.cfs_quota_us").write_text("50000\n", encoding="ascii")
        (cpu / "job" / "cpu.cfs_period_us").write_text("100000\n", encoding="ascii")
        (memory / "job" / "memory.limit_in_bytes").write_text(str(4 * GIB), encoding="ascii")
        (memory / "job" / "memory.usage_in_bytes").write_text(str(GIB), encoding="ascii")
        (memory / "memory.limit_in_bytes").write_text("9223372036854771712\n", encoding="ascii")
        result = hardware._linux_resources(proc)
        self.assertEqual(0.5, result["cpu"]["quota_cores"])
        self.assertEqual(4 * GIB, result["memory"]["total_bytes"])
        self.assertEqual(3 * GIB, result["memory"]["available_bytes"])

    def test_namespaced_cgroup_and_missing_usage_are_not_host_free_memory(self):
        root, proc = self.make_proc()
        mount = root / "cgroup space"
        mount.mkdir()
        (proc / "self" / "cgroup").write_text("0::/\n", encoding="ascii")
        escaped = str(mount).replace(" ", "\\040")
        (proc / "self" / "mountinfo").write_text(f"29 23 0:26 /outside/tenant {escaped} rw - cgroup2 cgroup rw\n", encoding="ascii")
        (mount / "memory.max").write_text(str(2 * GIB), encoding="ascii")
        result = hardware._linux_resources(proc)
        self.assertEqual(2 * GIB, result["memory"]["total_bytes"])
        self.assertIsNone(result["memory"]["available_bytes"])
        self.assertTrue(any("usage" in item.lower() for item in result["warnings"]))

    def test_unavailable_linux_fields_remain_unknown(self):
        root, proc = self.make_proc()
        (proc / "meminfo").write_text("MemTotal: 1048576 kB\nMemFree: 500000 kB\n", encoding="ascii")
        result = hardware._linux_resources(proc)
        self.assertIsNone(result["memory"]["host_available_bytes"])
        self.assertIsNone(result["memory"]["available_bytes"])
        self.assertIsNone(result["cpu"]["quota_cores"])
        self.assertTrue(result["warnings"])

    def test_cpu_list_ranges_count_without_materializing_every_cpu(self):
        self.assertEqual(6, hardware._cpu_set_count("0-3,2-5"))
        self.assertEqual(1000000001, hardware._cpu_set_count("0-1000000000"))
        self.assertIsNone(hardware._cpu_set_count("3-1"))
        self.assertIsNone(hardware._cpu_set_count("unknown"))

    def test_cpu_measurement_uses_smallest_affinity_and_quota_bound(self):
        measured = self.readings(32, 12 * GIB)
        measured["cpu"] = {"quota_cores": 1.5, "cpuset_count": 6, "sources": ["test quota"]}
        with patch.object(hardware.os, "cpu_count", return_value=32), \
             patch.object(hardware.os, "sched_getaffinity", return_value={2, 3}, create=True), \
             patch.object(hardware.sys, "platform", "linux"), \
             patch.object(hardware, "_linux_resources", return_value=measured):
            result = hardware.recommend_workers()
        self.assertEqual(1.5, result["cpu"]["available_cores"])
        self.assertEqual(2, result["cpu"]["affinity_count"])
        self.assertEqual(1, result["recommended_workers"])

    @unittest.skipUnless(os.name == "nt", "Native Windows APIs require Windows")
    def test_windows_native_physical_memory_is_actually_observed(self):
        result = hardware._windows_resources()
        self.assertGreater(result["memory"]["host_total_bytes"], 0)
        self.assertGreaterEqual(result["memory"]["host_available_bytes"], 0)
        self.assertLessEqual(result["memory"]["host_available_bytes"], result["memory"]["host_total_bytes"])
        self.assertIn("Windows GlobalMemoryStatusEx", result["memory"]["sources"])

    def test_real_host_reading_is_serializable_advice_with_no_settings_write(self):
        result = hardware.recommend_workers({"max_workers": 3})
        json.dumps(result, allow_nan=False)
        self.assertEqual(1, result["version"])
        self.assertGreaterEqual(result["recommended_workers"], 1)
        self.assertEqual(3, result["current_workers"])
        for section in ("cpu", "memory"):
            self.assertIsInstance(result[section]["sources"], list)
        self.assertEqual({"status": "not_measured"}, result["gpu"])


if __name__ == "__main__":
    unittest.main()
