"""The native gate must not activate a second daemon during owned startup."""
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from scripts import verify_native_credentials as gate


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("dbus-run-session"),
                     "A real isolated Linux D-Bus session is required")
class LinuxKeyringFixtureTests(unittest.TestCase):
    def test_native_gate_creates_a_bus_without_host_service_activation_paths(self):
        observations = []

        def inspect_configuration(command, **kwargs):
            paths = [arg.split("=", 1)[1] for arg in command if arg.startswith("--config-file=")]
            self.assertEqual(len(paths), 1)
            config = ET.parse(paths[0]).getroot()
            self.assertEqual(config.tag, "busconfig")
            for tag in ("servicedir", "standard_session_servicedirs", "include", "includedir"):
                self.assertEqual(list(config.iter(tag)), [], "The isolated fixture must not inherit service activation.")
            runtime = Path(kwargs["env"]["XDG_RUNTIME_DIR"])
            self.assertTrue(runtime.is_dir())
            self.assertEqual(config.findtext("listen"), "unix:tmpdir=" + str(runtime))
            observations.append(True)
            return subprocess.CompletedProcess(command, 0)

        with patch.object(sys, "argv", ["verify_native_credentials.py"]), \
                patch.object(gate.subprocess, "run", side_effect=inspect_configuration):
            gate.main()
        self.assertEqual(observations, [True])

    def test_isolated_bus_cannot_autostart_an_unowned_keyring(self):
        run = subprocess.run
        observed = []

        def inspect_bus(command, **kwargs):
            configuration = [arg for arg in command if arg.startswith("--config-file=")]
            self.assertEqual(len(configuration), 1,
                             "The native gate must isolate service activation before probing readiness.")
            program = r'''
import json, os
from jeepney.bus_messages import DBus
from jeepney.io.blocking import open_dbus_connection, Proxy
from jeepney.wrappers import DBusErrorResponse
with open_dbus_connection(bus="SESSION") as connection:
    bus = Proxy(DBus(), connection)
    assert bus.NameHasOwner("org.freedesktop.secrets") == (False,)
    try:
        bus.StartServiceByName("org.freedesktop.secrets")
    except DBusErrorResponse as error:
        assert error.name == "org.freedesktop.DBus.Error.ServiceUnknown", error.name
    else:
        raise AssertionError("An unowned keyring service was activated")
    assert bus.NameHasOwner("org.freedesktop.secrets") == (False,)
    assert bus.RequestName("org.freedesktop.secrets", 4) == (1,)
    assert bus.GetConnectionUnixProcessID("org.freedesktop.secrets") == (os.getpid(),)
print(json.dumps({"unowned_activation_rejected": True, "owned_registration_allowed": True}))
'''
            checked = run([command[0], *configuration, "--", sys.executable, "-c", program],
                          env=kwargs["env"], check=False, capture_output=True, text=True, timeout=15)
            if checked.returncode == 127 and "Failed to open socket: Operation not permitted" in checked.stderr:
                self.skipTest("This environment prohibits UNIX sockets; the real bus gate runs on native Linux CI.")
            self.assertEqual(checked.returncode, 0, checked.stderr)
            observed.append(json.loads(checked.stdout))
            return checked

        with patch.object(sys, "argv", ["verify_native_credentials.py"]), \
                patch.object(gate.subprocess, "run", side_effect=inspect_bus):
            gate.main()
        self.assertEqual(observed, [{"unowned_activation_rejected": True, "owned_registration_allowed": True}])


if __name__ == "__main__":
    unittest.main()
