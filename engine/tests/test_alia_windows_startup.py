"""Bounded per-user Run commands and exact Unicode Startup shortcuts."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import ctypes
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from getittaxed.intelligence.alia import windows_startup as startup


IDENTITY = "getittaxed-alia-0123456789ab"
OTHER = "getittaxed-alia-abcdef012345"


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.folder = self.root / "Startup"
        self.folder.mkdir()
        self.values, self.opened, self.written = {}, [], []

        def open_key(hive, path, reserved, permission):
            self.opened.append((hive, path, permission))
            return nullcontext("current-user")

        def query(key, name):
            if name not in self.values:
                raise FileNotFoundError(name)
            return self.values[name]

        def delete(key, name):
            if name not in self.values:
                raise FileNotFoundError(name)
            del self.values[name]

        self.registry = SimpleNamespace(HKEY_CURRENT_USER="HKCU", KEY_SET_VALUE=2, KEY_QUERY_VALUE=1, REG_SZ=1,
            CreateKeyEx=open_key, OpenKey=open_key, QueryValueEx=query, DeleteValue=delete,
            SetValueEx=lambda key, name, reserved, kind, value: self.values.update({name: (value, kind)}))
        self.enterContext(patch.dict(sys.modules, {"winreg": self.registry}))
        self.enterContext(patch.object(startup, "startup_folder", return_value=self.folder))

        def write_link(path, expected):
            self.written.append(path)
            path.write_text(json.dumps({key: expected[key] for key in ("target", "arguments", "working_directory")}))

        self.enterContext(patch.object(startup, "_write_shortcut", side_effect=write_link))
        self.enterContext(patch.object(startup, "_read_shortcut", side_effect=lambda path: json.loads(path.read_text())))

    @staticmethod
    def command(units):
        executable = r"C:\Trusted App\pythonw.exe"
        prefix = subprocess.list2cmdline([executable]) + " "
        return [executable, "x" * (units - startup.utf16_units(prefix))]

    def shortcut(self, identity=IDENTITY):
        return self.folder / (identity + ".lnk")

    def test_complete_run_command_at_native_limit_is_retained_and_read_back(self):
        command = self.command(260)
        result = startup.configure_registration(IDENTITY, command, True)
        self.assertEqual(result, {"registered": True, "backend": "windows_current_user_run"})
        detail = startup.inspect_registration(IDENTITY, command)
        self.assertEqual(detail["command"], subprocess.list2cmdline(command))
        self.assertEqual(detail["expected_command_utf16_units"], 260)
        self.assertEqual(detail["representations"], {"run": True, "shortcut": False})
        self.assertEqual(self.written, [])
        self.assertEqual({row[:2] for row in self.opened}, {("HKCU", startup.RUN_KEY)})

    def test_long_command_has_separate_complete_fields_and_no_owned_run_entry(self):
        command = self.command(261)
        self.values[IDENTITY] = ("obsolete", 1)
        self.values[OTHER] = ("unrelated", 1)
        self.shortcut(OTHER).write_text("unrelated shortcut")
        result = startup.configure_registration(IDENTITY, command, True)
        self.assertEqual(result, {"registered": True, "backend": "windows_current_user_startup_folder"})
        detail = startup.inspect_registration(IDENTITY, command)
        self.assertEqual(detail["representations"], {"run": False, "shortcut": True})
        self.assertEqual(detail["target"], command[0])
        self.assertEqual(detail["arguments"], subprocess.list2cmdline(command[1:]))
        self.assertEqual(detail["working_directory"], r"C:\Trusted App")
        self.assertEqual(self.values, {OTHER: ("unrelated", 1)})
        self.assertEqual(self.shortcut(OTHER).read_text(), "unrelated shortcut")

    def test_non_bmp_character_counts_as_two_utf16_units(self):
        command = self.command(260)
        command[-1] = command[-1][:-1] + "\U0001f600"
        self.assertEqual(len(subprocess.list2cmdline(command)), 260)
        self.assertEqual(startup.utf16_units(subprocess.list2cmdline(command)), 261)
        self.assertEqual(startup.configure_registration(IDENTITY, command, True)["backend"],
                         "windows_current_user_startup_folder")

    def test_stale_and_oversized_run_entries_are_present_but_not_registered(self):
        for command, value, kind in ((self.command(200), "different", 1),
                                      (self.command(200), subprocess.list2cmdline(self.command(200)), 2),
                                      (self.command(261), subprocess.list2cmdline(self.command(261)), 1)):
            with self.subTest(length=startup.utf16_units(value), kind=kind):
                self.values[IDENTITY] = (value, kind)
                detail = startup.inspect_registration(IDENTITY, command)
                self.assertTrue(detail["present"] and detail["representations"]["run"])
                self.assertFalse(detail["registered"])
                self.assertEqual(detail["run_value"], value)

    def test_each_stale_shortcut_field_is_rejected_without_removing_it(self):
        command = self.command(400)
        for field in ("target", "arguments", "working_directory"):
            with self.subTest(field=field):
                startup.configure_registration(IDENTITY, command, True)
                original = json.loads(self.shortcut().read_text())
                original[field] = "different"
                self.shortcut().write_text(json.dumps(original))
                detail = startup.inspect_registration(IDENTITY, command)
                self.assertFalse(detail["registered"])
                self.assertTrue(detail["present"] and detail["representations"]["shortcut"])
                self.assertEqual(json.loads(self.shortcut().read_text()), original)

    def test_switching_back_to_run_removes_only_the_owned_shortcut(self):
        startup.configure_registration(IDENTITY, self.command(400), True)
        self.shortcut(OTHER).write_text("other")
        result = startup.configure_registration(IDENTITY, self.command(200), True)
        self.assertTrue(result["registered"])
        self.assertFalse(self.shortcut().exists())
        self.assertEqual(self.shortcut(OTHER).read_text(), "other")

    def test_disabling_removes_both_owned_slots_even_when_new_command_is_invalid(self):
        self.values.update({IDENTITY: ("old", 1), OTHER: ("other", 1)})
        self.shortcut().write_text("old")
        self.shortcut(OTHER).write_text("other")
        result = startup.configure_registration(IDENTITY, ["invalid\ncommand"], False)
        self.assertFalse(result["registered"])
        self.assertEqual(self.values, {OTHER: ("other", 1)})
        self.assertFalse(self.shortcut().exists())
        self.assertEqual(self.shortcut(OTHER).read_text(), "other")

    def test_disable_still_removes_shortcut_when_registry_removal_fails(self):
        self.shortcut().write_text("owned")
        with patch.object(self.registry, "DeleteValue", side_effect=PermissionError("registry")):
            with self.assertRaises(PermissionError):
                startup.configure_registration(IDENTITY, self.command(300), False)
        self.assertFalse(self.shortcut().exists())

    def test_failed_shortcut_readback_never_removes_previous_run(self):
        self.values[IDENTITY] = ("previous", 1)
        with patch.object(startup, "_read_shortcut", return_value={"target": "wrong"}):
            with self.assertRaisesRegex(OSError, "complete login Startup"):
                startup.configure_registration(IDENTITY, self.command(300), True)
        self.assertEqual(self.values[IDENTITY], ("previous", 1))

    def test_partial_run_to_shortcut_transition_is_unregistered_until_old_entry_is_removed(self):
        self.values[IDENTITY] = ("previous", 1)
        command = self.command(400)
        with patch.object(self.registry, "DeleteValue", side_effect=PermissionError("registry")):
            with self.assertRaises(PermissionError):
                startup.configure_registration(IDENTITY, command, True)
        detail = startup.inspect_registration(IDENTITY, command)
        self.assertTrue(detail["matches_expected"])
        self.assertFalse(detail["registered"])
        self.assertEqual(detail["representations"], {"run": True, "shortcut": True})
        self.assertTrue(startup.configure_registration(IDENTITY, command, True)["registered"])
        self.assertEqual(startup.inspect_registration(IDENTITY, command)["representations"],
                         {"run": False, "shortcut": True})

    def test_partial_shortcut_to_run_transition_is_unregistered_until_old_file_is_removed(self):
        startup.configure_registration(IDENTITY, self.command(400), True)
        command = self.command(200)
        with patch.object(Path, "unlink", side_effect=PermissionError("shortcut")):
            with self.assertRaises(PermissionError):
                startup.configure_registration(IDENTITY, command, True)
        detail = startup.inspect_registration(IDENTITY, command)
        self.assertTrue(detail["matches_expected"])
        self.assertFalse(detail["registered"])
        self.assertEqual(detail["representations"], {"run": True, "shortcut": True})
        self.assertTrue(startup.configure_registration(IDENTITY, command, True)["registered"])
        self.assertEqual(startup.inspect_registration(IDENTITY, command)["representations"],
                         {"run": True, "shortcut": False})

    def test_process_limit_includes_terminating_null_and_rejects_bad_identity(self):
        self.assertTrue(startup.configure_registration(IDENTITY, self.command(32766), True)["registered"])
        prior = dict(self.values)
        written = len(self.written)
        for identity, command in ((IDENTITY, self.command(32767)), ("../foreign", self.command(200)),
                                   (IDENTITY, ["C:\\" + "x" * 260, "argument"]),
                                   (IDENTITY, ["relative.exe", "argument"]),
                                   (IDENTITY, [r"\root-relative.exe", "argument"]),
                                   (IDENTITY, [r"C:\trusted.exe", "line\nargument"])):
            with self.subTest(identity=identity, argument_length=len(command[-1])):
                with self.assertRaises(ValueError):
                    startup.configure_registration(identity, command, True)
        self.assertEqual(self.values, prior)
        self.assertEqual(len(self.written), written)


class NativeComContracts(unittest.TestCase):
    def fake_ole(self, initialized=0, create_result=0):
        ole = SimpleNamespace(CoInitializeEx=Mock(return_value=initialized), CoUninitialize=Mock())
        def create(class_id, outer, context, iid, output):
            ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = 100
            return create_result
        ole.CoCreateInstance = Mock(side_effect=create)
        return ole

    def test_com_failure_releases_every_acquired_interface_and_owned_apartment(self):
        ole = self.fake_ole()
        released = []
        def call(interface, index, result_type, types, *arguments):
            if index == 0:
                ctypes.cast(arguments[1], ctypes.POINTER(ctypes.c_void_p))[0] = 200
                return 0
            if index == 2:
                released.append(interface.value)
                return 0
            raise AssertionError(index)
        with patch.object(startup, "_ole32", return_value=ole), patch.object(startup, "_call", side_effect=call):
            with self.assertRaisesRegex(RuntimeError, "operation"):
                with startup._shell_link():
                    raise RuntimeError("operation")
        self.assertEqual(released, [200, 100])
        ole.CoUninitialize.assert_called_once_with()

    def test_changed_apartment_is_not_uninitialized_and_partial_creation_is_released(self):
        for initialization in (0x80010106, 1):
            with self.subTest(initialization=initialization):
                ole = self.fake_ole(initialization, 0x80004005)
                released = []
                with patch.object(startup, "_ole32", return_value=ole), \
                        patch.object(startup, "_release", side_effect=lambda value: released.append(value.value)):
                    with self.assertRaises(OSError):
                        with startup._shell_link():
                            self.fail("Failed creation cannot yield")
                self.assertEqual(released, [None, 100])
                self.assertEqual(ole.CoUninitialize.call_count, int(initialization == 1))

    def test_persistent_interface_failure_still_releases_link_and_apartment(self):
        ole = self.fake_ole()
        released = []
        with patch.object(startup, "_ole32", return_value=ole), \
                patch.object(startup, "_call", return_value=0x80004002), \
                patch.object(startup, "_release", side_effect=lambda value: released.append(value.value)):
            with self.assertRaises(OSError):
                with startup._shell_link():
                    self.fail("Failed interface query cannot yield")
        self.assertEqual(released, [None, 100])
        ole.CoUninitialize.assert_called_once_with()

    def test_release_failure_does_not_skip_other_interface_or_apartment_cleanup(self):
        ole = self.fake_ole()
        releases = []
        def call(interface, index, result_type, types, *arguments):
            ctypes.cast(arguments[1], ctypes.POINTER(ctypes.c_void_p))[0] = 200
            return 0
        def release(interface):
            releases.append(interface.value)
            if interface.value == 200:
                raise OSError("release")
        with patch.object(startup, "_ole32", return_value=ole), patch.object(startup, "_call", side_effect=call), \
                patch.object(startup, "_release", side_effect=release):
            with self.assertRaisesRegex(OSError, "release"):
                with startup._shell_link():
                    pass
        self.assertEqual(releases, [200, 100])
        ole.CoUninitialize.assert_called_once_with()

    def test_known_folder_uses_current_user_and_frees_result_on_failure(self):
        buffer = ctypes.create_unicode_buffer(str(Path(tempfile.gettempdir()).absolute()))
        for outcome in (0, 0x80004005):
            with self.subTest(outcome=outcome):
                def find(folder, flags, token, output):
                    self.assertEqual(bytes(folder._obj), bytes(startup.FOLDERID_STARTUP))
                    self.assertEqual(flags, 0x4000)
                    self.assertIsNone(token)
                    ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(buffer)
                    return outcome
                shell = SimpleNamespace(SHGetKnownFolderPath=Mock(side_effect=find))
                ole = SimpleNamespace(CoTaskMemFree=Mock())
                with patch.object(ctypes, "WinDLL", return_value=shell, create=True), \
                        patch.object(startup, "_ole32", return_value=ole):
                    if outcome:
                        with self.assertRaises(OSError):
                            startup.startup_folder()
                    else:
                        self.assertEqual(startup.startup_folder(), Path(buffer.value))
                self.assertEqual(ole.CoTaskMemFree.call_count, 1)
                self.assertEqual(ole.CoTaskMemFree.call_args.args[0].value, ctypes.addressof(buffer))

    def test_failed_staged_shortcut_keeps_previous_file_and_cleans_temporary(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / (IDENTITY + ".lnk")
            path.write_bytes(b"previous")
            @contextmanager
            def interfaces():
                yield ctypes.c_void_p(1), ctypes.c_void_p(2)
            with patch.object(startup, "_shell_link", interfaces), patch.object(startup, "_call", return_value=0), \
                    patch.object(startup, "_read_shortcut", return_value={"target": "wrong"}):
                with self.assertRaisesRegex(OSError, "complete Startup"):
                    startup._write_shortcut(path, startup._expected(RegistrationTests.command(400)))
            self.assertEqual(path.read_bytes(), b"previous")
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_readback_rejects_linked_or_unbounded_owned_file_before_com(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / (IDENTITY + ".lnk")
            path.write_bytes(b"x" * (1024 * 1024 + 1))
            with patch.object(startup, "_shell_link", side_effect=AssertionError("No COM load allowed")):
                with self.assertRaises(ValueError):
                    startup._read_shortcut(path)
                path.unlink()
                path.mkdir()
                with self.assertRaises(ValueError):
                    startup._read_shortcut(path)
                with patch.object(Path, "lstat", return_value=SimpleNamespace(
                        st_mode=stat.S_IFREG | 0o600, st_size=100, st_file_attributes=0x400)):
                    with self.assertRaises(ValueError):
                        startup._read_shortcut(path)

    @unittest.skipUnless(os.name == "nt", "Requires actual Unicode Windows Shell Link COM")
    def test_native_unicode_shortcut_preserves_long_quoted_arguments(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / (IDENTITY + ".lnk")
            command = [str(Path(sys.executable).absolute()), "-B", "-X", "utf8", "synthetic runtime.py", "supervise",
                       "--data-dir", "C:\\Synthetic space\\" + "\u03b1\U0001f600" * 160]
            expected = startup._expected(command)
            self.assertEqual(expected["representation"], "shortcut")
            startup._write_shortcut(path, expected)
            actual = startup._read_shortcut(path)
            self.assertTrue(startup._same_link(actual, expected))
            self.assertEqual(actual["arguments"], subprocess.list2cmdline(command[1:]))


if __name__ == "__main__":
    unittest.main()
