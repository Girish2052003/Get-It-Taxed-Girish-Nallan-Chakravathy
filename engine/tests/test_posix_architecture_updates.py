"""Foreign-format, architecture and permission rejection; metadata fixtures are not native acceptance."""
import base64
import ctypes
import errno
import hashlib
import io
import json
import os
import stat
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from getittaxed import __version__
from getittaxed.architecture import (ArchitectureError, SUPPORTED_PLATFORMS, _darwin_native_architecture, _darwin_sysctl_int, architecture_info,
    binary_architectures, binary_identity, installed_platform, native_payload_files)
from getittaxed.config import DEFAULTS, atomic_json
from getittaxed.updates import UpdateError, UpdateManager, canonical, executable_files, sha256_file
from engine.tests.update_fixtures import elf_header, macho_header, pe_header, release_payload, write_payload


class NativeIdentityTests(unittest.TestCase):
    def test_failed_or_ambiguous_macos_native_probe_never_claims_untranslated_x64(self):
        base = {"hw.cputype": (0x01000007, 0), "hw.optional.arm64": (None, errno.ENOENT),
                "sysctl.proc_translated": (None, errno.ENOENT)}
        for name in base:
            for value in ((None, errno.EPERM), (None, errno.EIO), (2, 0)):
                observed = {**base, name: value}
                with self.subTest(name=name, value=value), patch("getittaxed.architecture._darwin_sysctl_int", side_effect=observed.__getitem__):
                    self.assertEqual(_darwin_native_architecture("x86_64")[0], "unknown")

    def test_native_intel_missing_optional_nodes_and_rosetta_remain_distinct(self):
        cases = (
            (7, (None, errno.ENOENT), (None, errno.ENOENT), "x86_64", "x64"),
            (0x01000007, (None, errno.ENOENT), (None, errno.ENOENT), "x86_64", "x64"),
            (0x01000007, (0, 0), (0, 0), "x86_64", "x64"),
            (0x0100000C, (1, 0), (0, 0), "arm64", "arm64"),
            (0x01000007, (1, 0), (1, 0), "x86_64", "arm64"),
            (0x0100000C, (1, 0), (1, 0), "x86_64", "arm64"),
            (0x01000007, (1, 0), (0, 0), "x86_64", "unknown"),
            (0x01000007, (0, 0), (1, 0), "x86_64", "unknown"),
            (0x0100000C, (1, 0), (1, 0), "arm64", "unknown"),
            (0x01000007, (0, 0), (0, 0), "arm64", "unknown"),
        )
        for cpu, arm, translated, measured, expected in cases:
            observations = {"hw.cputype": (cpu, 0), "hw.optional.arm64": arm, "sysctl.proc_translated": translated,
                            "hw.cpu64bit_capable": (1, 0)}
            with self.subTest(observations=observations, measured=measured), patch("getittaxed.architecture._darwin_sysctl_int", side_effect=observations.__getitem__):
                actual, source = _darwin_native_architecture(measured)
                self.assertEqual(actual, expected)
                self.assertIn("hw.cputype=", source)
                self.assertIn("sysctl.proc_translated=", source)

        for capability in ((0, 0), (2, 0), (None, errno.ENOENT), (None, errno.EPERM)):
            observations = {"hw.cputype": (7, 0), "hw.optional.arm64": (None, errno.ENOENT),
                            "sysctl.proc_translated": (None, errno.ENOENT), "hw.cpu64bit_capable": capability}
            with self.subTest(capability=capability), patch("getittaxed.architecture._darwin_sysctl_int", side_effect=observations.__getitem__):
                self.assertEqual(_darwin_native_architecture("x86_64")[0], "unknown")

    def test_native_sysctl_integer_read_preserves_errno_and_rejects_short_buffer(self):
        def query(name, value, size, new_value, new_length):
            self.assertEqual((name, new_value, new_length), (b"hw.cputype", None, 0))
            ctypes.cast(value, ctypes.POINTER(ctypes.c_int))[0] = 0x01000007
            return 0
        with patch("getittaxed.architecture.ctypes.CDLL", return_value=SimpleNamespace(sysctlbyname=query)):
            self.assertEqual(_darwin_sysctl_int("hw.cputype"), (0x01000007, 0))
        def missing(*_):
            ctypes.set_errno(errno.ENOENT)
            return -1
        with patch("getittaxed.architecture.ctypes.CDLL", return_value=SimpleNamespace(sysctlbyname=missing)):
            self.assertEqual(_darwin_sysctl_int("hw.cputype"), (None, errno.ENOENT))
        def short(name, value, size, new_value, new_length):
            ctypes.cast(size, ctypes.POINTER(ctypes.c_size_t))[0] = 1
            return 0
        with patch("getittaxed.architecture.ctypes.CDLL", return_value=SimpleNamespace(sysctlbyname=short)):
            self.assertEqual(_darwin_sysctl_int("hw.cputype"), (None, errno.EIO))

    @unittest.skipUnless(sys.platform == "darwin", "Actual macOS sysctl identity requires a native Mac")
    def test_actual_macos_cpu_and_translation_queries_establish_native_identity(self):
        info = architecture_info()
        self.assertIn(info["native_platform"], {"osx-x64", "osx-arm64"}, info["source"])
        self.assertIn(info["process_platform"], {"osx-x64", "osx-arm64"})
        self.assertIn("hw.cputype=", info["source"])

    def test_same_processor_never_conflates_three_operating_system_formats(self):
        for architecture in ("x64", "arm64"):
            for form, factory in (("PE", pe_header), ("ELF", elf_header), ("Mach-O", macho_header)):
                self.assertEqual(binary_identity(io.BytesIO(factory(architecture))), (form, {architecture}))
        for data in (b"\x7fELF" + bytes(60), elf_header()[:60], macho_header()[:15], b"#!/bin/sh\nexit 0\n"):
            with self.assertRaises(ArchitectureError):
                binary_architectures(io.BytesIO(data))

    def test_universal_macho_checks_actual_slice_architectures_and_overlap(self):
        fat = bytearray(160)
        struct.pack_into(">II", fat, 0, 0xcafebabe, 2)
        struct.pack_into(">IIIII", fat, 8, 0x01000007, 0, 64, 32, 5)
        struct.pack_into(">IIIII", fat, 28, 0x0100000c, 0, 128, 32, 5)
        fat[64:96], fat[128:160] = macho_header("x64"), macho_header("arm64")
        self.assertEqual(binary_architectures(io.BytesIO(fat)), {"x64", "arm64"})
        bad = bytearray(fat)
        bad[128:160] = macho_header("x64")
        with self.assertRaisesRegex(ArchitectureError, "disagrees"):
            binary_architectures(io.BytesIO(bad))
        struct.pack_into(">I", fat, 36, 64)
        with self.assertRaisesRegex(ArchitectureError, "overlap"):
            binary_architectures(io.BytesIO(fat))

    def test_every_platform_pins_native_desktop_and_private_interpreter(self):
        with tempfile.TemporaryDirectory() as temporary:
            for target in sorted(SUPPORTED_PLATFORMS):
                root = Path(temporary) / target
                write_payload(root, target)
                self.assertEqual(installed_platform(root / "app"), target)
                interpreter = root / "app" / native_payload_files(target)[1]
                # Same CPU, wrong OS cannot be rescued by a matching marker.
                interpreter.write_bytes(elf_header("arm64" if target.endswith("arm64") else "x64")
                                        if not target.startswith("linux-") else macho_header())
                with self.assertRaisesRegex(ArchitectureError, "component"):
                    installed_platform(root / "app")

    @unittest.skipIf(os.name == "nt", "The existing native Windows API gate covers this platform")
    def test_actual_posix_executable_is_measured_without_guessing_from_pointer_width(self):
        info = architecture_info()
        self.assertIn(info["process_arch"], binary_architectures(sys.executable))
        self.assertIn(info["process_platform"], SUPPORTED_PLATFORMS)


class PosixUpdateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.key = Ed25519PrivateKey.generate()
        self.public = base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.settings = {**DEFAULTS, "updates": {"trusted_public_key": self.public}}

    def package(self, target="linux-x64", *, permissions=None, signed_executables=None, override=None):
        payload = release_payload(target)
        payload.update(override or {})
        names = ["app/" + name for name in native_payload_files(target)]
        manifest = {"version": "9.0.0", "platform": target, "min_engine_version": "0.3.0",
                    "files": {name: hashlib.sha256(data).hexdigest() for name, data in payload.items()},
                    "executable_files": names if signed_executables is None else signed_executables}
        path = self.root / (target + ".gitu")
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("manifest.json", canonical(manifest))
            archive.writestr("signature.ed25519", base64.b64encode(self.key.sign(canonical(manifest))))
            for name, data in payload.items():
                entry = zipfile.ZipInfo(name)
                entry.create_system = 3
                mode = (permissions or {}).get(name, 0o755 if name in names else 0o644)
                entry.external_attr = (stat.S_IFREG | mode) << 16
                archive.writestr(entry, data)
        return path

    def manager(self, target="linux-x64"):
        root = self.root / ("installed-" + target)
        payload = write_payload(root, target)
        atomic_json(root / "manifest.json", {"version": __version__, "platform": target,
                    "files": {name: hashlib.sha256(data).hexdigest() for name, data in payload.items()},
                    "executable_files": ["app/" + name for name in native_payload_files(target)]})
        launcher = root / "GetItTaxed"
        launcher.write_text("#!/bin/sh\nexit 1\n")
        launcher.chmod(0o755)
        (root / "bootstrap").mkdir()
        (root / "bootstrap/release-public-key.txt").write_text(self.public)
        return UpdateManager(self.root / "data", self.settings, install_root=root)

    def test_signed_posix_packages_stage_permissions_and_keep_publisher_proof(self):
        for target in ("linux-x64", "linux-arm64", "osx-x64", "osx-arm64"):
            manager = self.manager(target)
            package = self.package(target)
            self.assertTrue(manager.inspect(package)["verified"])
            if os.name == "nt":
                continue  # NTFS does not establish native POSIX executable bits.
            result = manager.install(package)
            root = manager.install_root
            self.assertEqual(result["activation_executable"], str(root / "GetItTaxed"))
            stage = root / ".update-staging/app"
            self.assertEqual(stat.S_IMODE((stage / "GetItTaxed.Desktop").stat().st_mode), 0o755)
            self.assertEqual(stat.S_IMODE((stage / "engine/getittaxed/__main__.py").stat().st_mode), 0o644)
            manifest = json.loads((stage / "installed-release.json").read_text())
            self.key.public_key().verify(base64.b64decode((stage / "installed-release.signature").read_text()), canonical(manifest))
            self.assertEqual(json.loads((root / "update-transaction.json").read_text())["platform"], target)

    def test_signature_does_not_authorize_foreign_os_or_runtime_or_unsigned_permissions(self):
        manager = self.manager()
        with self.assertRaisesRegex(UpdateError, "installed application platform"):
            manager.inspect(self.package("osx-x64"))
        with self.assertRaisesRegex(UpdateError, "component"):
            manager.inspect(self.package(override={"app/engine/runtime/bin/python3.12": pe_header()}))
        for changed in ({"app/GetItTaxed.Desktop": 0o644}, {"app/engine/getittaxed/__main__.py": 0o4755},
                        {"app/GetItTaxed.Desktop": 0o777}):
            with self.assertRaisesRegex(UpdateError, "permission"):
                manager.inspect(self.package(permissions=changed))
        with self.assertRaisesRegex(UpdateError, "permission"):
            manager.inspect(self.package(signed_executables=[]))

    def test_old_x64_feed_cannot_offer_a_windows_package_to_linux(self):
        manager = self.manager()
        release = {"version": "9.0.0", "sha256": "a" * 64, "download_url": "http://127.0.0.1/file"}
        import httpx
        feed = {"release": release, "signature": base64.b64encode(self.key.sign(canonical(release))).decode()}
        manager.settings["updates"]["manifest_url"] = "http://127.0.0.1/feed"
        client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=feed)))
        self.addCleanup(client.close)
        with patch("getittaxed.updates.httpx.Client", return_value=client), self.assertRaisesRegex(UpdateError, "linux-x64"):
            manager.check()


if __name__ == "__main__":
    unittest.main()
