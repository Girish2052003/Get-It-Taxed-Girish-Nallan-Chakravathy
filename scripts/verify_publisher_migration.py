"""Actual old-key rejection, trusted installer handoff, new-key update and rollback.

This gate uses real published 0.5 binaries, real production installers and a
separately built acceptance-only newer version. No installed pin is patched and
no updater version check or native activation protocol is bypassed.
"""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from published_release_history import PUBLISHED_CLIENTS, load_published_installers
from release_trust import LEGACY_FINAL_VERSION, acceptance_version
from upgrade_learning_fixture import file_fingerprints
from verify_native_distribution import (LINUX_ABI_MODE, execution_mode, native_execution_verdict,
                                        sha256_file, verify_linux_abi_evidence)

MIGRATION_CHECKS = ("old_key_rejected_new_signature", "actual_trusted_installer_executed",
                    "installed_program_matches_production_portable", "publisher_trust_changed_by_installer",
                    "all_user_files_retained_by_installer", "saved_settings_bytes_retained",
                    "builtin_feed_migrated_with_custom_trust_preserved", "prior_learning_model_reused",
                    "post_installer_recovery_component", "new_key_update_and_rollback")


def key_digest(value):
    return hashlib.sha256(value.strip().encode("ascii")).hexdigest()


def validate_migration_result(result, platform, installed_version, *, allow_wow64=False):
    from verify_published_upgrade import validate_upgrade_result
    previous, current = LEGACY_FINAL_VERSION, acceptance_version(installed_version)
    expected = [("original", previous), ("installer_handoff", installed_version), ("staged", installed_version),
                ("activated", current), ("rolled_back", installed_version), ("reactivated", current)]
    if (result.get("schema") != 2 or result.get("installer_handoff_performed") is not True
            or result.get("from_version") != previous or result.get("to_version") != current
            or result.get("installed_version") != installed_version or result.get("acceptance_only") is not True
            or [(item.get("stage"), item.get("version")) for item in result.get("stages", [])] != expected):
        raise ValueError("Publisher migration lacks the actual ordered installer, update and rollback transitions.")
    if any(result.get("verified", {}).get(name) is not True for name in MIGRATION_CHECKS):
        raise ValueError("Publisher migration lacks a required trust or retained-state check.")
    handoff = result.get("trust_handoff", {})
    repository = Path(__file__).resolve().parents[1]
    expected_old = key_digest((repository / "packaging/release-public-key-v1.txt").read_text())
    expected_new = key_digest((repository / "engine/getittaxed/release-public-key.txt").read_text())
    if (handoff.get("old_public_key_sha256") == handoff.get("new_public_key_sha256")
            or handoff.get("old_public_key_sha256") != expected_old or handoff.get("new_public_key_sha256") != expected_new
            or any(not re.fullmatch(r"[0-9a-f]{64}", str(handoff.get(name)))
                   for name in ("old_public_key_sha256", "new_public_key_sha256", "production_update_sha256",
                                "production_portable_sha256", "installer_sha256"))
            or handoff.get("old_key_rejection", {}).get("signature_rejected") is not True
            or handoff.get("old_key_rejection", {}).get("staged") is not False):
        raise ValueError("Publisher migration has incomplete key, installer or authentic rejection evidence.")
    original = result["stages"][0]
    mode = execution_mode(original.get("runtime_architecture", {}), platform, allow_wow64)
    if (original.get("private_engine_origin_verified") is not True or original.get("platform") != platform
            or original.get("execution_mode") != mode or result.get("execution_mode") != mode
            or original.get("native_execution") is not native_execution_verdict(mode)):
        raise ValueError("Publisher migration did not execute the actual original native client.")
    if mode == LINUX_ABI_MODE:
        verify_linux_abi_evidence(original, platform, require_current_observation=False)
    # Reuse every established ordinary update preservation/native check after
    # the explicit installer baseline. The original-key stage is checked above.
    ordinary = {**result, "from_version": installed_version,
                "stages": [{**result["stages"][1], "stage": "original"}, *result["stages"][2:]],
                "verified": {**result["verified"], "original_recovery_component": True}}
    validate_upgrade_result(ordinary, platform, installed_version, current, allow_wow64=allow_wow64)


class InstallerHandoff:
    def __init__(self, *, portable, installer, production_update, old_installer, installed_version):
        self.portable = Path(portable).resolve()
        self.installer = Path(installer).resolve() if installer else None
        self.production_update = Path(production_update).resolve()
        self.old_installer = Path(old_installer).resolve() if old_installer else None
        self.installed_version = installed_version
        self.current = acceptance_version(installed_version)
        self.repository = Path(__file__).resolve().parents[1]
        self.old_key = (self.repository / "packaging/release-public-key-v1.txt").read_text().strip()
        self.new_key = (self.repository / "engine/getittaxed/release-public-key.txt").read_text().strip()
        if self.old_key == self.new_key:
            raise ValueError("Publisher migration requires two distinct explicit public trust roots.")

    @staticmethod
    def windows_setup(setup, root, platform, *, log):
        if setup is None or not setup.is_file():
            raise ValueError("Actual old and current Windows installer files are required.")
        subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-",
                        "/DIR=" + str(root), "/ARCH=" + platform.removeprefix("win-"), "/LOG=" + str(log)],
                       check=True, timeout=300)

    @staticmethod
    def compare_windows_install(root, reference, platform):
        from verify_installer_architecture import installed_population
        actual = installed_population(root, platform)
        expected = json.loads((reference / "manifest.json").read_text())
        if actual != expected or sha256_file(root / "GetItTaxed.Launcher.exe") != sha256_file(reference / "GetItTaxed.Launcher.exe"):
            raise ValueError("The actual installer program differs from its authenticated portable population.")

    def prepare(self, old_portable, root, platform, previous, prepare_portable):
        if previous != LEGACY_FINAL_VERSION:
            raise ValueError("Publisher handoff must begin with the actual final original-key release.")
        if platform.startswith("win-"):
            recorded = load_published_installers().get(previous, {}).get(platform)
            if recorded is None or self.old_installer is None or sha256_file(self.old_installer) != recorded["sha256"]:
                raise ValueError("The old Windows installer differs from its exact observed published asset; it was not executed.")
            reference = root.with_name(root.name + "-old-portable-reference")
            prepared = prepare_portable(old_portable, reference, platform, previous)
            self.windows_setup(self.old_installer, root, platform, log=root.with_name(root.name + "-old-installer.log"))
            self.compare_windows_install(root, reference, platform)
            prepared["actual_old_installer_sha256"] = sha256_file(self.old_installer)
        else:
            prepared = prepare_portable(old_portable, root, platform, previous)
        self.reference = root.with_name(root.name + "-production-portable-reference")
        prepare_portable(self.portable, self.reference, platform, self.installed_version)
        if (self.reference / "app/engine/getittaxed/release-public-key.txt").read_text().strip() != self.new_key:
            raise ValueError("The production portable does not contain the new explicit publisher key.")
        # A bad/corrupt package failing the old key would not demonstrate a key
        # handoff. First authenticate the exact production package with v2.
        sys.path.insert(0, str(self.repository / "engine"))
        from getittaxed.updates import UpdateManager
        checked = UpdateManager(root.parent / (root.name + "-inspection"),
                    {"updates": {"trusted_public_key": self.new_key}}, inspection_platform=platform).inspect(self.production_update)
        manifest = json.loads((self.reference / "manifest.json").read_text())
        if checked["version"] != self.installed_version or checked["manifest"]["files"] != manifest["files"]:
            raise ValueError("The production update differs from the current installer application.")
        return prepared

    def perform(self, root, data, platform, script, environment):
        before = file_fingerprints(data)
        old_program = file_fingerprints(root / "app")
        rejection = script("""from getittaxed.updates import UpdateManager,UpdateError
from getittaxed.config import SettingsStore
manager=UpdateManager(sys.argv[1],SettingsStore(sys.argv[1]).get())
assert manager.public_key==sys.argv[4]
try:
 manager.install(sys.argv[3])
except UpdateError as exc:
 assert 'signature verification failed' in str(exc).casefold(), str(exc)
 print(json.dumps({'signature_rejected':True,'error':str(exc),'staged':False}))
else:
 raise AssertionError('The actual old client accepted an update signed only by the new key')
""", self.production_update, self.old_key)
        if (root / "update-transaction.json").exists() or file_fingerprints(root / "app") != old_program:
            raise AssertionError("Rejected old-key update modified or staged the original program.")
        if file_fingerprints(data) != before:
            raise AssertionError("The rejected old-key update changed existing user data.")
        if platform.startswith("win-"):
            self.windows_setup(self.installer, root, platform, log=root.with_name(root.name + "-handoff-installer.log"))
            self.compare_windows_install(root, self.reference, platform)
            installer_hash = sha256_file(self.installer)
            observation = {"kind": "actual_windows_setup", "separate_user_appdata_preserved": True}
        else:
            command = [str(self.reference / "bootstrap/runtime/bin/python3.12"), "-I", "-B",
                       str(self.reference / "bootstrap/install_user.py"), "--seed", str(self.reference),
                       "--destination", str(root), "--migrate-publisher-trust"]
            executed = subprocess.run(command, check=True, timeout=300, capture_output=True, text=True, env=environment)
            observation = json.loads(executed.stdout.strip().splitlines()[-1])
            if observation.get("publisher_trust_migrated") is not True:
                raise AssertionError("The actual Linux installer did not perform its explicit publisher handoff.")
            installer_hash = sha256_file(self.portable)
        for path in ("app/engine/getittaxed/release-public-key.txt", *(() if platform.startswith("win-") else ("bootstrap/release-public-key.txt",))):
            if (root / path).read_text().strip() != self.new_key:
                raise AssertionError("The actual installer did not establish the new publisher key.")
        if file_fingerprints(data) != before:
            raise AssertionError("The actual publisher installer changed user files, settings, credentials, history or models.")
        for name in ("rollback", "rollback-failed", ".failed-update", ".update-staging"):
            if (root / name).exists():
                raise AssertionError("Old-key program recovery history remains selectable under the new publisher.")
        return {"old_public_key_sha256": key_digest(self.old_key), "new_public_key_sha256": key_digest(self.new_key),
                "production_update_sha256": sha256_file(self.production_update),
                "production_portable_sha256": sha256_file(self.portable), "installer_sha256": installer_hash,
                "old_key_rejection": rejection, "installer_observation": observation,
                "preserved_user_files": before, "explicit_installer_handoff": True,
                "installer_authentication": "User-selected publisher installer; source-bound release hashes and native build provenance checked before execution"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old-portable", type=Path, required=True)
    parser.add_argument("--production-portable", type=Path, required=True)
    parser.add_argument("--installer", type=Path, help="Required actual Windows production Setup.exe; Linux uses the verified portable seed")
    parser.add_argument("--old-installer", type=Path, help="Required actual Windows 0.5 Setup.exe")
    parser.add_argument("--production-update", type=Path, required=True)
    parser.add_argument("--next-update", type=Path, required=True, help="New-key signed acceptance-only newer application")
    parser.add_argument("--installed-version", required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--allow-wow64", action="store_true")
    parser.add_argument("--inside-session", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform.startswith("linux") and args.inside_session is None:
        from verify_native_credentials import isolated_session_command
        with tempfile.TemporaryDirectory(prefix="getittaxed-trust-handoff-") as temporary:
            root = Path(temporary); environment = dict(os.environ)
            for name in ("XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME"):
                location = root / name.lower(); location.mkdir(mode=0o700); environment[name] = str(location)
            command = isolated_session_command(root, environment,
                        [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], "--inside-session", str(root)])
            subprocess.run(command, env=environment, check=True, timeout=1800)
        return
    handoff = InstallerHandoff(portable=args.production_portable, installer=args.installer,
                              production_update=args.production_update, old_installer=args.old_installer,
                              installed_version=args.installed_version)
    from verify_published_upgrade import verify
    with tempfile.TemporaryDirectory(prefix="getittaxed-trust-keyring-") as temporary:
        if os.name == "nt":
            fixture = nullcontext()
        else:
            from verify_native_credentials import native_fixture
            fixture = native_fixture(args.inside_session or Path(temporary), "gnome-keyring-daemon")
        with fixture:
            result = verify(args.old_portable, args.next_update, args.workspace, args.evidence,
                            platform=args.platform, previous=LEGACY_FINAL_VERSION, current=handoff.current,
                            allow_wow64=args.allow_wow64,
                            public_key=handoff.repository / "packaging/release-public-key-v1.txt", handoff=handoff)
    print(json.dumps({key: result[key] for key in ("passed", "platform", "from_version", "installed_version", "to_version")}))


if __name__ == "__main__":
    main()
