"""Import-header validation is separate from runtime/native inference execution."""
import tempfile
import unittest
from pathlib import Path

from getittaxed.local_models import LocalModelError, _native_runtime_platform, _official_runtime_asset, _validate_native_runtime
from engine.tests.test_platform_autodetection import elf_image


class RuntimeAbiSelectionTests(unittest.TestCase):
    def test_custom_linux_architectures_have_no_official_download_fallback(self):
        for architecture in ("x86", "arm32", "riscv32", "riscv64", "ppc64le", "s390x", "loongarch64"):
            info = {"system": "Linux", "native_arch": architecture, "process_arch": architecture}
            with self.subTest(architecture=architecture):
                self.assertEqual(_native_runtime_platform(info), "linux-" + architecture)
                with self.assertRaisesRegex(LocalModelError, "official"):
                    _official_runtime_asset({"assets": []}, info)

    def validate(self, data, architecture, abi, libc="glibc"):
        with tempfile.TemporaryDirectory() as temporary:
            (Path(temporary) / "ollama").write_bytes(data)
            return _validate_native_runtime(temporary, "ollama", [{"path": "ollama", "executable": True}],
                {"system": "Linux", "native_arch": architecture, "process_arch": architecture},
                environment={"libc": {"name": libc}, "executable_abi": {"architecture": architecture, "float_abi": abi}})

    def test_riscv_double_float_import_is_an_inspection_not_execution(self):
        result = self.validate(elf_image(243, flags=4), "riscv64", "double")
        self.assertEqual(result["platform"], "linux-riscv64")
        self.assertEqual(result["native_files_checked"], 1)
        self.assertFalse(result["execution_verified"])

    def test_arm_hard_and_soft_float_or_unknown_abi_are_not_interchangeable(self):
        hard = elf_image(40, 32, flags=0x05000400, interpreter="/lib/ld-linux-armhf.so.3")
        self.assertEqual(self.validate(hard, "arm32", "hard")["platform"], "linux-arm32")
        for observed in (None, "unknown", "soft"):
            with self.subTest(observed=observed), self.assertRaisesRegex(LocalModelError, "floating-point ABI"):
                self.validate(hard, "arm32", observed)
        with self.assertRaisesRegex(LocalModelError, "libc"):
            self.validate(hard, "arm32", "hard", "musl")

    def test_unknown_or_foreign_loader_rejects_even_when_cpu_matches(self):
        for loader in ("/lib/ld-musl-x86_64.so.1", "/custom/unobserved-loader"):
            with self.subTest(loader=loader), self.assertRaisesRegex(LocalModelError, "libc"):
                self.validate(elf_image(interpreter=loader), "x64", None)


if __name__ == "__main__":
    unittest.main()
