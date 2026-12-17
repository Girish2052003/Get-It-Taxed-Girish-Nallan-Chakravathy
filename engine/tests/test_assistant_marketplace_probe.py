"""Safeguards for the packaged assistant release check, with disposable profiles."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.desktop_plugin import bound_files, write_export
from scripts import verify_assistant_package as probe


class MarketplaceProbe(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.env = probe.isolated_environment(self.home)

    def test_isolation_overrides_profile_paths_and_drops_inherited_secrets(self):
        with patch.dict(os.environ, {"HOME": "private", "LOCALAPPDATA": "private", "USERPROFILE": "private",
                                     "CODEX_HOME": "private", "OPENAI_API_KEY": "synthetic"}):
            env = probe.isolated_environment(self.home)
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME", "TEMP", "TMP", "TMPDIR"):
            self.assertEqual(env[key], str(self.home))
        self.assertNotIn("CODEX_HOME", env)
        self.assertNotIn("OPENAI_API_KEY", env)
        marker = self.home / "unrelated.txt"
        marker.write_bytes(b"untouched")
        with self.assertRaisesRegex(ValueError, "empty temporary home"):
            probe.verify(self.home)
        self.assertEqual(list(self.home.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"untouched")

    def test_same_bound_files_and_private_command_are_required_for_both_sources(self):
        files = bound_files("1" * 32)
        probe.register_source(self.home, files)
        source = self.home / ".codex/plugins/get-it-taxed"
        archive = self.home / "export.zip"
        write_export(archive, files)
        self.assertEqual(probe.plugin_files(source), probe.plugin_files(archive))
        command = probe.plugin_command(probe.plugin_files(source))
        self.assertTrue(Path(command[0]).samefile(sys.executable))
        self.assertEqual(command[-1], "1" * 32)
        for field, value in (("cwd", str(self.home)), ("args", ["other", "1" * 32]),
                             ("type", "http"), ("command", str(archive))):
            launch = json.loads(files["mcp.json"])
            launch["mcpServers"]["get-it-taxed"][field] = value
            with self.subTest(field=field), self.assertRaises(AssertionError):
                probe.plugin_command({**files, "mcp.json": json.dumps(launch).encode()})

    def test_revocation_evidence_requires_a_refusal_and_no_reply(self):
        def check(program):
            command = [sys.executable, "-B", "-E", "-u", "-c", "import sys; sys.stdin.readline(); " + program]
            with probe.wire(command, probe.ENGINE, self.env) as (exchange, _):
                exchange({"method": "tools/call", "id": 1}, expect_revoked=True)

        check("sys.exit(2)")
        for program in ("sys.exit(1)", "sys.exit(0)", """print('{"id": 1, "result": {}}'); sys.exit(2)"""):
            with self.subTest(program=program), self.assertRaises(AssertionError):
                check(program)
