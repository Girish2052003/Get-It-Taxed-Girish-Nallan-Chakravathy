"""Upgrade and roll back an actual published cross-platform client with real signatures.

Every updater call runs in the selected portable's private interpreter. Neither
the production key nor application bytes are changed. An isolated CI rehearsal
can provide an ephemeral inspection key in memory. Its results are inadmissible
for production publication. Synthetic user data lives only in this isolated acceptance workspace.
"""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from published_release_history import PUBLISHED_CLIENTS, require_newer_release, version_components
from upgrade_learning_fixture import (LEARNING_CHECKS, LEARNING_COMPANY, file_fingerprints, memory_snapshot,
                                      verify_memory_transition)
from verify_native_distribution import (LINUX_ABI_MODE, execution_mode, native_execution_verdict,
                                        private_interpreter, require_host_family, sha256_file, verify_linux_abi_evidence)


def validate_upgrade_result(result, platform, previous, current, *, allow_wow64=False):
    if result.get("ephemeral_test_key") or result.get("candidate_only"):
        raise ValueError("A candidate-only rehearsal cannot establish publisher trust.")
    _validate_transition(result, platform, previous, current, allow_wow64, "production_publisher_signature")


def checks_pairing(platform, previous, current):
    return (platform in {"win-x64", "win-arm64"} and version_components(previous) >= (0, 9, 0)
            and version_components(current) >= (0, 9, 2))


def _validate_transition(result, platform, previous, current, allow_wow64, signature_check):
    require_newer_release(current, [previous])
    if result.get("passed") is not True or result.get("upgrade_performed") is not True:
        raise ValueError("A successful actual published-version upgrade is required.")
    if (result.get("platform"), result.get("from_version"), result.get("to_version")) != (platform, previous, current):
        raise ValueError("Published upgrade receipt has the wrong release or platform identity.")
    stages = result.get("stages", [])
    expected = [("original", previous), ("staged", previous), ("activated", current),
                ("rolled_back", previous), ("reactivated", current)]
    if [(stage.get("stage"), stage.get("version")) for stage in stages] != expected:
        raise ValueError("Published upgrade receipt lacks an actual ordered version transition.")
    for stage in stages:
        measured = execution_mode(stage.get("runtime_architecture", {}), platform, allow_wow64)
        historical_linux = (measured == LINUX_ABI_MODE
                            and stage.get("runtime_architecture", {}).get("emulated") is False
                            and "running_executable_verified" not in stage
                            and all(row.get("execution_mode", "native") == "native"
                                    and row.get("native_execution", True) is True for row in (stage, result)))
        if not historical_linux:
            if any(row.get("execution_mode", "native") != measured
                   or row.get("native_execution", True) is not native_execution_verdict(measured)
                   for row in (stage, result)):
                raise ValueError("Published upgrade evidence mislabels native or WOW64 execution.")
            if measured == LINUX_ABI_MODE:
                verify_linux_abi_evidence(stage, platform, require_current_observation=stage["version"] == current)
        if stage.get("platform") != platform or stage.get("private_engine_origin_verified") is not True:
            raise ValueError("A published upgrade stage did not run through its actual installed private engine.")
    required = ("protected_credential", "provider_configuration", "verified_tasks_and_attempts",
                "approved_audit_memory", "legacy_source_rows", "independent_desktop_workbook_oracle",
                "original_recovery_component", signature_check,
                "approved_historical_examples", "historical_artifact_integrity", "historical_method_retrieval",
                "new_memory_bytes_retained_through_rollback", "new_memory_retrieved_after_reupgrade")
    if version_components(current) >= (0, 5, 0):
        required += ("legacy_memory_schema_retained", *LEARNING_CHECKS)
    if any(result.get("verified", {}).get(name) is not True for name in required):
        raise ValueError("Published upgrade receipt is missing a required preservation or execution check.")
    if checks_pairing(platform, previous, current) and (
        result.get("plugin_pairing_retained") is not True
        or result.get("paired_before_update") is not True
        or result.get("paired_during_rollback") is not True
        or type(result.get("operations")) is not int or result["operations"] < 1
    ):
        raise ValueError("The original plugin pairing must survive upgrade, rollback and reactivation.")


def verify(old_portable, update, workspace, evidence, *, platform, previous, current, allow_wow64=False,
           public_key=None, handoff=None, rehearsal_key=None):
    trial = rehearsal_key is not None
    if trial and (platform not in {"win-x64", "win-arm64"} or handoff or public_key or allow_wow64):
        raise ValueError("Rehearsal requires an isolated native Windows client.")
    require_host_family(platform)
    require_newer_release(current, [previous])
    recorded = PUBLISHED_CLIENTS.get(previous, {}).get(platform)
    if recorded is None:
        raise ValueError("No such actually published client appears in the verified release registry.")
    if previous in {"0.1.0", "0.2.0"}:
        raise ValueError("Use the retained legacy Windows upgrade gate for this earlier protocol.")
    old_portable, update = Path(old_portable).resolve(), Path(update).resolve()
    root, evidence = Path(workspace).absolute(), Path(evidence).absolute()
    if evidence.is_relative_to(root):
        raise ValueError("Upgrade evidence must remain outside the isolated application installation.")
    if sha256_file(old_portable) != recorded["sha256"]:
        raise ValueError("Actual published portable bytes differ from their recorded release provenance.")
    if platform.startswith("win-"):
        from windows_runtime import native_process, require_execution
        host_mode = require_execution(native_process(), platform.removeprefix("win-"),
                                      allow_wow64 and platform == "win-x86")
        from verify_installer_architecture import prepare_portable
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
        from getittaxed.architecture import architecture_info
        host_mode = execution_mode(architecture_info(), platform)
        from posix_portable import prepare_portable
    prepared = (handoff.prepare(old_portable, root, platform, previous, prepare_portable) if handoff
                else prepare_portable(old_portable, root, platform, previous))
    engine = root / "app/engine"
    interpreter = private_interpreter(root, platform)
    launcher = root / ("GetItTaxed.Launcher.exe" if platform.startswith("win-") else "GetItTaxed")
    data = root / "preserved-user-data"
    repository = Path(__file__).resolve().parents[1]
    expected_pin = Path(public_key or repository / "engine/getittaxed/release-public-key.txt").read_bytes().strip()
    if (engine / "getittaxed/release-public-key.txt").read_bytes().strip() != expected_pin:
        raise ValueError("The published application uses a different publisher trust root.")
    recovery_files = [launcher]
    if not platform.startswith("win-"):
        recovery_files.extend(path for path in (root / "bootstrap").rglob("*") if path.is_file())
    recovery_hashes = {path.relative_to(root).as_posix(): sha256_file(path) for path in recovery_files}
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for name in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "GETITTAXED_DEVELOPMENT_CREDENTIALS"):
        environment.pop(name, None)

    def invoke(*arguments, timeout=300):
        # Both the updater and its recorded parent must exit before activation.
        # The real native protocol is retained; no wait PID is removed from it.
        trampoline = "import subprocess,sys;sys.exit(subprocess.run(sys.argv[1:]).returncode)"
        command = [str(interpreter), *([] if platform.startswith("win-") else ["-I"]), "-B", "-X", "utf8", *map(str, arguments)]
        result = subprocess.run([sys.executable, "-I", "-c", trampoline, *command], capture_output=True,
                                text=True, timeout=timeout, env=environment)
        if result.returncode:
            raise RuntimeError("The actual installed private engine failed: " + result.stderr[-4000:])
        return result.stdout

    def script(code, *arguments):
        checked = """import json,sys
from pathlib import Path
import getittaxed
assert Path(getittaxed.__file__).resolve().is_relative_to(Path(sys.argv[2]).resolve()), 'Published private engine origin differs'
""" + code
        return json.loads(invoke("-c", checked, data, engine, *arguments).strip().splitlines()[-1])

    def memory_fixture(action, fixture):
        # This is only the public acceptance fixture. Every memory/source API it
        # imports comes from the already origin-checked private installation.
        if action not in {"seed_history", "observe_history", "seed_report_only", "observe_report_only"}:
            raise ValueError("Unknown upgrade memory fixture action")
        return script("""sys.path.insert(0,sys.argv[3])
import upgrade_memory_fixture
print(json.dumps(getattr(upgrade_memory_fixture,sys.argv[4])(sys.argv[1],json.loads(sys.argv[5]))))
""", Path(__file__).parent, action, json.dumps(fixture))

    def learning_fixture(action, *, company=LEARNING_COMPANY):
        if action not in {"seed_learning", "observe_learning"}:
            raise ValueError("Unknown upgrade learning fixture action")
        return script("""sys.path.insert(0,sys.argv[3])
import upgrade_learning_fixture
print(json.dumps(getattr(upgrade_learning_fixture,sys.argv[4])(sys.argv[1],company=sys.argv[5])))
""", Path(__file__).parent, action, company)

    checks, stages = [], []
    receipt = {"schema": 1, "passed": False, "upgrade_performed": False, "platform": platform,
               "execution_mode": host_mode, "native_execution": native_execution_verdict(host_mode),
               "from_version": previous, "to_version": current, "old_portable_sha256": recorded["sha256"],
               "update_sha256": sha256_file(update), "prepared_portable": prepared,
               "stages": stages, "checks": checks, "verified": {}}
    signature_check = "ephemeral_signature" if trial else "production_publisher_signature"
    if trial:
        receipt.update(candidate_only=True, ephemeral_test_key=True)
    baseline = handoff.installed_version if handoff else previous
    if handoff:
        receipt.update(schema=2, installed_version=baseline, acceptance_only=True,
                       installer_handoff_performed=False)

    def observe(label, expected):
        measured = script("""from getittaxed.architecture import architecture_info,installed_platform
assert Path(sys.executable).samefile(Path(sys.argv[3]))
running={}
if sys.platform.startswith("linux"):
 import hashlib
 executable=Path("/proc/self/exe")
 assert executable.samefile(Path(sys.argv[3]))
 with executable.open("rb") as handle:
  running={"running_executable_verified":True,"private_runtime_sha256":hashlib.file_digest(handle,"sha256").hexdigest()}
print(json.dumps({'version':getittaxed.__version__,'platform':installed_platform(),
 'runtime_architecture':architecture_info(),'private_engine_origin_verified':True,**running}))
""", interpreter)
        if measured["version"] != expected or measured["platform"] != platform:
            raise AssertionError("Actual published version transition differs from the intended stage.")
        mode = execution_mode(measured["runtime_architecture"], platform, allow_wow64)
        if mode != host_mode:
            raise AssertionError("The published private engine execution differs from the measured acceptance host.")
        measured.update(execution_mode=mode, native_execution=native_execution_verdict(mode))
        if mode == LINUX_ABI_MODE:
            verify_linux_abi_evidence(measured, platform, require_current_observation=expected == current)
            if measured["private_runtime_sha256"] != sha256_file(interpreter):
                raise AssertionError("The Linux stage did not run the authenticated private interpreter.")
        measured["stage"] = label
        stages.append(measured)

    def activate():
        subprocess.run([str(launcher), "--activate", "--no-launch"], check=True, timeout=300, env=environment)

    inspect_state = """import sqlite3
from getittaxed.config import SettingsStore
from getittaxed.audit_memory import MemoryStore
store=SettingsStore(sys.argv[1]); settings=store.get()
with sqlite3.connect(Path(sys.argv[1])/'audit.db') as database:
 rows=database.execute('SELECT run,branch,logical,attempts,state FROM audit_tasks ORDER BY run,branch,logical').fetchall()
fields=('id','protocol','model','base_url','max_output_tokens','timeout_seconds','temperature')
memory=MemoryStore(sys.argv[1]); entry=memory.get(sys.argv[3]); status=memory.status()
print(json.dumps({'profiles':[{key:p.get(key) for key in fields} for p in settings['profiles']],
 'roles':settings['roles'],'max_workers':settings['max_workers'],'network_mode':settings['network_mode'],
 'allow_remote_ai':settings['allow_remote_ai'],
 'credential_retained':store.credentials.get('published-upgrade-fixture')=='synthetic-published-upgrade-token',
 'tasks':rows,'memory_entry':entry,'memory_preferences':{k:status[k] for k in ('schema','enabled','auto_learn')}}))
"""
    inspect_sources = """import hashlib
from getittaxed.catalog_proof import verify_catalog
from getittaxed.sources import iter_records
checked=[]
for path in sorted(Path(sys.argv[1]).rglob('source-inventory.json')):
 inventory=json.loads(path.read_text(encoding='utf-8')); verify_catalog(inventory)
 rows=[]
 for table in sorted(inventory['tables'],key=lambda t:t['id']):
  items=list(iter_records(inventory,table['id']))
  assert len(items)==table['row_count']
  rows.extend({'table':table['id'],'record':item} for item in items)
 checked.append({'inventory':str(path.relative_to(sys.argv[1])),'records':len(rows),
                 'rows_sha256':hashlib.sha256(json.dumps(rows,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()})
assert checked and sum(item['records'] for item in checked)>0
print(json.dumps(checked))
"""
    install = """from getittaxed.updates import UpdateManager
from getittaxed.config import SettingsStore
print(json.dumps(UpdateManager(sys.argv[1],SettingsStore(sys.argv[1]).get()).install(sys.argv[3])))
"""
    def stage_package():
        if not trial:
            return script(install, update)
        # Exercise the supported manual update path in a fresh disposable
        # profile. Never persist the test key or change the installed key.
        return script("""from getittaxed.updates import UpdateManager, UpdateError
from getittaxed.config import SettingsStore
settings = SettingsStore(sys.argv[1]).get()
if settings["updates"].get("trusted_public_key"):
    raise RuntimeError("The rehearsal needs a clean default profile")
try:
    UpdateManager(sys.argv[1],settings).inspect(sys.argv[3])
except UpdateError as e:
    if "signature verification failed" not in str(e):
        raise
else:
    raise RuntimeError("A test archive unexpectedly passed production authentication")
settings["updates"]["trusted_public_key"] = sys.argv[4]
print(json.dumps(UpdateManager(sys.argv[1], settings).install(sys.argv[3])))
""", update, rehearsal_key)

    rollback = """from getittaxed.updates import UpdateManager
from getittaxed.config import SettingsStore
print(json.dumps(UpdateManager(sys.argv[1],SettingsStore(sys.argv[1]).get()).rollback()))
"""
    try:
        observe("original", previous)
        demo_record = json.loads(invoke("-m", "getittaxed", "demo", "--data-dir", data).strip().splitlines()[-1])["result"]
        created = script("""from getittaxed.config import SettingsStore
from getittaxed.audit_memory import MemoryStore
store=SettingsStore(sys.argv[1]); settings=store.get()
settings['profiles']=[{'id':'published-upgrade-fixture','protocol':'openai_chat','model':'synthetic-upgrade-fixture',
 'base_url':'http://127.0.0.1:19000','api_key':'synthetic-published-upgrade-token','max_output_tokens':4096,
 'timeout_seconds':73,'temperature':0.2}]
settings['roles']={role:'published-upgrade-fixture' for role in ('planner','verifier','repair')}
settings['max_workers']=2; store.save(settings)
memory=MemoryStore(sys.argv[1]); memory.configure(enabled=True,auto_learn=False)
print(json.dumps(memory.dispatch('memory.add_mapping',{'company':'Synthetic Published Upgrade Company',
 'mapping_kind':'field','logical':'Quantity','physical':'Units'})))
""")
        before = script(inspect_state, created["id"])
        if not before["credential_retained"] or not before["tasks"] or before["memory_entry"]["trust"] != "user_approved":
            raise AssertionError("Original published client did not establish the retained user-state fixture.")
        old_sources = script(inspect_sources)
        historical_fixture = memory_fixture("seed_history", demo_record)
        historical_before = memory_fixture("observe_history", historical_fixture)
        memory_files = {p.relative_to(data / "memory").as_posix(): sha256_file(p)
                        for p in (data / "memory").rglob("*") if p.is_file()}
        original_memory_files = dict(memory_files)
        has_learning = version_components(current) >= (0, 5, 0)
        legacy_memory = memory_snapshot(data) if has_learning else None
        migration = None

        def retained(*, initialize_learning_schema=False):
            nonlocal memory_files, migration
            if script(inspect_state, created["id"]) != before:
                raise AssertionError("Published upgrade changed credentials, configuration, approved memory or original task attempts.")
            if script(inspect_sources) != old_sources:
                raise AssertionError("Published upgrade changed retained source populations or cannot read the original row stores.")
            if memory_fixture("observe_history", historical_fixture) != historical_before:
                raise AssertionError("Published upgrade changed approved historical examples, artifact integrity or actual method retrieval.")
            current_memory = {p.relative_to(data / "memory").as_posix(): sha256_file(p)
                              for p in (data / "memory").rglob("*") if p.is_file()}
            if initialize_learning_schema:
                migration = verify_memory_transition(legacy_memory, memory_snapshot(data), memory_files, current_memory)
                # Only after every legacy row, column, object and artifact has
                # been verified can the documented additive schema be frozen.
                memory_files = current_memory
            elif current_memory != memory_files:
                raise AssertionError("Published upgrade changed the retained audit-memory database bytes.")
            if {name: sha256_file(root / name) for name in recovery_hashes} != recovery_hashes:
                raise AssertionError("An application update replaced the original independent recovery component.")

        if handoff:
            prior_learning = learning_fixture("seed_learning")
            before_settings = (data / "settings.json").read_bytes()
            script("""from getittaxed.config import SettingsStore
for label,updates in [('custom',{'manifest_url':'https://example.test/updates','trusted_public_key':'explicit-custom-key'}),
 ('disabled',{'manifest_url':'','feed_configured':True,'trusted_public_key':''}),
 ('custom-trust',{'manifest_url':sys.argv[3],'trusted_public_key':'explicit-custom-key'})]:
 path=Path(sys.argv[1])/'trust-settings-fixtures'/label
 path.mkdir(parents=True,exist_ok=True)
 (path/'settings.json').write_text(json.dumps({'profiles':[],'updates':{**updates,'auto_check':False,'auto_download':False}}))
print(json.dumps({'created':True}))
""", "https://raw.githubusercontent.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/main/updates/stable.json")
            receipt["trust_handoff"] = handoff.perform(root, data, platform, script, environment)
            if (data / "settings.json").read_bytes() != before_settings:
                raise AssertionError("The trusted installer rewrote saved user preferences.")
            observe("installer_handoff", baseline)
            recovery_files = [launcher]
            if not platform.startswith("win-"):
                recovery_files.extend(path for path in (root / "bootstrap").rglob("*") if path.is_file())
            recovery_hashes = {path.relative_to(root).as_posix(): sha256_file(path) for path in recovery_files}
            retained()
            after_learning = learning_fixture("observe_learning")
            for field in ("models_sha256", "model_versions", "scores", "ranking", "feedback"):
                if after_learning[field] != prior_learning[field]:
                    raise AssertionError("The installed application did not retain and reuse the actual prior learning model: " + field)
            script("""from getittaxed.config import SettingsStore
from getittaxed.update_trust import STABLE_UPDATE_FEED
assert SettingsStore(sys.argv[1]).get()['updates']['manifest_url']==STABLE_UPDATE_FEED
for path in (Path(sys.argv[1])/'trust-settings-fixtures').iterdir():
 saved=json.loads((path/'settings.json').read_text())['updates']
 actual=SettingsStore(path).get()['updates']
 assert all(actual[key]==value for key,value in saved.items())
print(json.dumps({'builtin_feed_migrated':True,'custom_trust_and_disabled_feed_retained':True}))
""")
            receipt["installer_handoff_performed"] = True
            checks.append("Actual old client rejected the new publisher signature; the explicit trusted installer preserved all user files and established the new recovery trust baseline")

        # Pair exactly once on the old installation. Compare the authorization
        # separately from the version and operation count, which can both change.
        check_pairing = checks_pairing(platform, baseline, current)
        if check_pairing or trial:
            from verify_plugin_activation import observe_binding
            profile = root / "synthetic-pairing"
        if check_pairing:
            original_binding = observe_binding(root / "app", profile, "prepare", expected_version=baseline)
            receipt["paired_before_update"] = True
        staged = stage_package()
        if staged.get("version") != current or not Path(staged["activation_executable"]).samefile(launcher):
            raise AssertionError("The actual old updater did not stage the intended signed update through its recovery launcher.")
        observe("staged", baseline)
        activate(); observe("activated", current); retained(initialize_learning_schema=has_learning)
        if check_pairing:
            paired = observe_binding(root / "app", profile, "activated", expected_version=current)
            if paired["binding"] != original_binding["binding"]:
                raise AssertionError("The update replaced a previously approved pairing.")
        elif trial:
            paired = observe_binding(root / "app", profile, "prepare", expected_version=current)
        if trial:
            checks.append("Default publisher rejected the test package. The isolated test key authenticated it.")
        else:
            checks.append("Installer-established client authenticated the acceptance-only package signed by the current publisher key; activation preserved user state and legacy source rows"
                      if handoff else "Original published client authenticated the production-signed update; actual activation preserved user state and legacy source rows")
        integration = root / "upgraded-desktop-audit"
        subprocess.run([str(launcher), "--integration-test", str(integration)], check=True, timeout=300, env=environment)
        subprocess.run([sys.executable, str(Path(__file__).with_name("verify_demo.py")), str(integration)], check=True, timeout=30, env=environment)
        checks.append("Actual upgraded desktop and private engine passed the independent two-branch workbook oracle")
        report_only_fixture = memory_fixture("seed_report_only", historical_fixture)
        report_only_before = memory_fixture("observe_report_only", report_only_fixture)
        # This is a deliberate user-data addition by the newer application.
        # Subsequent rollback/re-upgrade must preserve its new exact bytes too.
        memory_files = {p.relative_to(data / "memory").as_posix(): sha256_file(p)
                        for p in (data / "memory").rglob("*") if p.is_file()}
        # A handoff already retained a real prior model. Teach a distinct scope
        # here so this stage proves new learning without reusing its receipts.
        learning_company = LEARNING_COMPANY + " After Upgrade" if handoff else LEARNING_COMPANY
        learning_before = learning_fixture("seed_learning", company=learning_company) if has_learning else None
        learning_files = file_fingerprints(data / "intelligence") if has_learning else None
        if has_learning and not learning_files:
            raise AssertionError("The installed new application did not persist its evaluated learning model.")

        def retained_learning_bytes(expected_files):
            observed_files = file_fingerprints(data / "intelligence") if has_learning else None
            if has_learning and observed_files != expected_files:
                raise AssertionError("Rollback or re-upgrade changed the retained learning model, preferences or lifecycle bytes.")
            return observed_files

        script(rollback); activate()
        rollback_learning_files = retained_learning_bytes(learning_files)
        observe("rolled_back", baseline); retained()
        if check_pairing:
            if original_binding != observe_binding(root / "app", profile, "rolled_back", expected_version=baseline):
                raise AssertionError("Rollback failed to restore the previous plugin with its original pairing.")
            receipt["paired_during_rollback"] = True
        checks.append("Real rollback retained new report-only memory bytes and reopened preexisting historical methods; the old binary was not asked to interpret the new record kind")
        # Historical retrieval in the rolled-back client may record a new ML
        # decision. Preserve that actual use as the next activation's baseline.
        reupgrade_learning_files = file_fingerprints(data / "intelligence") if has_learning else None
        stage_package(); activate()
        reactivated_learning_files = retained_learning_bytes(reupgrade_learning_files)
        # Check both activation boundaries before application observation/use.
        observe("reactivated", current); retained()
        if memory_fixture("observe_report_only", report_only_fixture) != report_only_before:
            raise AssertionError("Re-upgrade changed or could not retrieve the new approved report-only memory.")
        if trial or check_pairing:
            if paired != observe_binding(root / "app", profile, "recovered", expected_version=current):
                raise AssertionError("Reactivation lost the paired plugin binding or changed the catalog.")
            receipt.update(plugin_pairing_retained=True, operations=paired["operations"])
            checks.append("Reactivation preserved the plugin, operation inventory, theme and font size")
        if not trial:
            checks.append("The same acceptance-only update activated again under the new publisher key and retained exact historical record populations"
                      if handoff else "The same production-signed update activated again and retained exact historical record populations")
        if has_learning:
            if learning_fixture("observe_learning", company=learning_company) != learning_before:
                raise AssertionError("Re-upgrade could not reuse the exact evaluated learning model and preference state.")
            checks.append("New learning configuration, scoped preferences and evaluated JSON model survived rollback byte-for-byte; re-upgrade reused the same model for actual predictions")
        receipt["verified"] = {key: True for key in ("protected_credential", "provider_configuration", "verified_tasks_and_attempts",
                                                     "approved_audit_memory", "legacy_source_rows", "independent_desktop_workbook_oracle",
                                                     "original_recovery_component", signature_check,
                                                     "approved_historical_examples", "historical_artifact_integrity", "historical_method_retrieval",
                                                     "new_memory_bytes_retained_through_rollback", "new_memory_retrieved_after_reupgrade")}
        if has_learning:
            receipt["verified"].update({key: True for key in ("legacy_memory_schema_retained", *LEARNING_CHECKS)})
            receipt["memory_schema_transition"] = migration
            receipt["learning_preservation"] = {"files": learning_files, "reupgrade_files": reupgrade_learning_files,
                "byte_boundaries": {"rollback": {"before": learning_files, "after": rollback_learning_files},
                                    "reupgrade": {"before": reupgrade_learning_files, "after": reactivated_learning_files}},
                "observation": learning_before,
                "old_binary_interpretation_tested": False, "actual_prediction_after_reupgrade": True,
                "financial_acceptance_claimed": False}
        receipt.update(passed=True, upgrade_performed=True, retained_source_populations=old_sources,
                       original_approved_memory_files=original_memory_files, approved_memory_files=memory_files,
                       recovery_component_files=recovery_hashes,
                       memory_preservation={"historical_examples": len(historical_before["entries"]),
                                            "historical_artifacts": len(historical_before["artifacts"]),
                                            "historical_method_hints": len(historical_before["hints"]),
                                            "new_report_only_entries": len(report_only_before["entries"]),
                                            "new_report_only_hints": len(report_only_before["hints"]),
                                            "new_kind_interpretation_by_old_binary_tested": False,
                                            "financial_acceptance_claimed": False})
        if trial:
            receipt["verified"]["production_publisher_signature"] = False
            _validate_transition(receipt, platform, previous, current, False, "ephemeral_signature")
        elif handoff:
            from verify_publisher_migration import MIGRATION_CHECKS, validate_migration_result
            receipt["verified"].pop("original_recovery_component")
            receipt["verified"].update({name: True for name in MIGRATION_CHECKS})
            validate_migration_result(receipt, platform, baseline, allow_wow64=allow_wow64)
        else:
            validate_upgrade_result(receipt, platform, previous, current, allow_wow64=allow_wow64)
    except Exception as exc:
        receipt["passed"] = False
        receipt["error"] = type(exc).__name__ + ": " + str(exc)
        raise
    finally:
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_portable", type=Path)
    parser.add_argument("update", type=Path)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--from-version", required=True)
    parser.add_argument("--to-version", required=True)
    parser.add_argument("--allow-wow64", action="store_true", help="Verify explicit x86-on-x64 compatibility without claiming native 32-bit Windows")
    parser.add_argument("--public-key", type=Path, help="Expected archived public trust root; never changes the actual installed client's key")
    parser.add_argument("--inside-session", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    for field in ("old_portable", "update", "workspace", "evidence"):
        setattr(args, field, getattr(args, field).absolute())
    if sys.platform.startswith("linux") and args.inside_session is None:
        from verify_native_credentials import isolated_session_command
        with tempfile.TemporaryDirectory(prefix="getittaxed-published-upgrade-") as temporary:
            root = Path(temporary)
            environment = dict(os.environ)
            for name in ("XDG_DATA_HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME"):
                location = root / name.lower(); location.mkdir(mode=0o700)
                environment[name] = str(location)
            command = isolated_session_command(root, environment,
                        [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], "--inside-session", str(root)])
            subprocess.run(command, env=environment, check=True, timeout=1800)
        return
    with tempfile.TemporaryDirectory(prefix="getittaxed-published-keyring-") as temporary:
        if os.name == "nt":
            fixture = nullcontext()
        else:
            from verify_native_credentials import native_fixture
            fixture = native_fixture(args.inside_session or Path(temporary), "gnome-keyring-daemon")
        with fixture:
            result = verify(args.old_portable, args.update, args.workspace, args.evidence,
                            platform=args.platform, previous=args.from_version, current=args.to_version,
                            allow_wow64=args.allow_wow64, public_key=args.public_key)
    print(json.dumps({key: result[key] for key in ("passed", "platform", "from_version", "to_version")}))


if __name__ == "__main__":
    main()
