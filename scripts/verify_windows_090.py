"""Require prior Windows checks and the expanded application-control and update tests."""
from verify_windows_083 import ENGINE, NATIVE, main, require, review_installed


TARGETS = {"win-x64", "win-arm64"}
CASES = {"x64-native", "arm64-native", "arm64-compatible-x64"}
CONTROL = {"control_catalog": 8, "full_control": 9, "control_pipe": 5, "control_authorization": 20,
           "personal_marketplace": 15, "desktop_plugin": 9, "assistant_marketplace_probe": 3,
           "plugin_lifecycle": 9, "session_files": 2, "control_extensions": 7,
           "paired_models": 4, "paired_ocr": 1, "paired_supplements": 6, "paired_loopback_delivery": 4, "paired_provisioning_cancel": 1,
           "paired_ollama_offline": 9, "paired_updates": 5, "control_workflows": 18, "control_reads": 8, "paired_evidence": 7, "measure_control_coverage": 7,
           "automatic_updates": 9, "windows_64_delivery": 2, "feedback_connections": 5}
CHECKS = {**ENGINE, **CONTROL}

INSTALLED = {
    **NATIVE,
    "assistant_control": (
        "live_activity.assistant_file_free_pairing workspace.windows_personalization.assistant_sections "
        "live_activity.assistant_pairing_actions live_activity.assistant_install_url_validation "
        "live_activity.assistant_independent_app_grant workspace.windows_personalization.assistant_live_theme "
        "workspace.windows_personalization.assistant_navigation workspace.windows_personalization.assistant_pace"
    ),
    "update_controls": "mandatory_update_controls_and_probe_isolation automatic_restart_waits_for_audit_release mandatory_update_display_progress_and_retry",
    "status_recovery": "terminal_event_ownership_reconciled provider_autosave_before_worker_selection",
}


def review(directory, matrix, commit, run, *, version="0.9.0"):
    report = review_installed(directory, matrix, commit, run, version=version,
                              platforms=TARGETS, installer_cases=CASES, engine=CHECKS, native_checks=INSTALLED)
    # verify_v07_matrix already reconciled every test identity and outcome.
    # Require each supported architecture to execute these new tests itself.
    required = {test for group in CONTROL for test in report["engine_tests"][group]}
    for target in TARGETS:
        skipped = matrix["platform_test_inventory"]["per_platform"][target]["skipped"]
        require(required.isdisjoint(skipped), f"Required control test skipped on {target}")
    report["control_tests_per_windows_target"] = len(required)
    report["limits"].append("Local protocol and installer checks do not prove availability in a ChatGPT account.")
    return report


if __name__ == "__main__":
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
    from getittaxed import __version__
    from functools import partial
    main(partial(review, version=__version__))
