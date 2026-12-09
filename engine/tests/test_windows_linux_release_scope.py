"""Current scope must preserve every actual Windows/Linux migration gate."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from published_release_history import previous_client_matrix, PUBLISHED_CLIENTS


class WindowsLinuxReleaseScopeTests(unittest.TestCase):
    def test_current_upgrade_matrix_covers_prior_windows_linux_clients(self):
        cases = previous_client_matrix("0.4.0")["include"]
        self.assertEqual({item["case"] for item in cases}, {
            "0.1.0-win-x64", "0.2.0-win-x64", "0.3.0-win-x64",
            "0.3.0-win-arm64", "0.3.0-linux-x64", "0.3.0-linux-arm64",
        })
        for item in cases:
            self.assertEqual(item["sha256"], PUBLISHED_CLIENTS[item["from_version"]][item["platform"]]["sha256"])

    def test_scope_change_keeps_apple_historical_identities_available(self):
        self.assertEqual(set(PUBLISHED_CLIENTS["0.3.0"]), {
            "win-x64", "win-arm64", "linux-x64", "linux-arm64", "osx-x64", "osx-arm64",
        })


if __name__ == "__main__":
    unittest.main()
