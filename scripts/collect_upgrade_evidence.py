"""Require every recorded historical client gate before publishing an update."""
import argparse
import json
from pathlib import Path

from combine_update_feeds import update_asset
from published_release_history import previous_client_matrix, version_components
from upgrade_learning_fixture import LEARNING_CHECKS
from verify_native_distribution import sha256_file
from verify_published_upgrade import validate_upgrade_result
from release_trust import acceptance_version, migration_matrix, rotated, upgrade_matrix


def collect(directory, version):
    directory = Path(directory)
    expected = upgrade_matrix(version)["include"] if rotated(version) else previous_client_matrix(version)["include"]
    names = {"upgrade-from-" + item["case"] + ".json" for item in expected}
    actual = {path.name for path in directory.glob("upgrade-from-*.json")}
    if actual != names:
        raise ValueError("Published upgrade evidence does not cover the exact historical client population.")
    receipts = []
    for item in expected:
        target = item.get("to_version", version)
        result = json.loads((directory / ("upgrade-from-" + item["case"] + ".json")).read_text(encoding="utf-8-sig"))
        if (result.get("passed") is not True or result.get("from_version") != item["from_version"]
                or result.get("to_version") != target or result.get("old_portable_sha256") != item["sha256"]):
            raise ValueError("Published upgrade evidence differs from its required historical client identity.")
        if result.get("update_sha256") != sha256_file(directory / update_asset(target, item["platform"])):
            raise ValueError("Published upgrade evidence authenticated different update bytes.")
        if item["from_version"] not in ("0.1.0", "0.2.0"):
            expected_mode = item["execution_mode"]
            validate_upgrade_result(result, item["platform"], item["from_version"], target,
                                    allow_wow64=expected_mode == "wow64_compatibility")
            if result.get("execution_mode", "native") != expected_mode:
                raise ValueError("Published upgrade evidence differs from its declared execution mode.")
        elif item["platform"] != "win-x64" or not isinstance(result.get("checks"), list) or len(result["checks"]) < 6:
            raise ValueError("The retained original Windows upgrade checks did not complete.")
        if version_components(target) >= (0, 5, 0) and any(result.get("verified", {}).get(key) is not True for key in LEARNING_CHECKS):
            raise ValueError("The installed learning state did not survive rollback and real prediction after re-upgrade.")
        receipts.append({"case": item["case"], "platform": item["platform"], **result})
    combined = {"schema": 1, "passed": True, "to_version": version, "expected_client_count": len(expected), "upgrades": receipts}
    if rotated(version):
        from verify_publisher_migration import validate_migration_result
        migrations = migration_matrix(version)["include"]
        expected_names = {"publisher-migration-" + item["platform"] + ".json" for item in migrations}
        if {path.name for path in directory.glob("publisher-migration-*.json")} != expected_names:
            raise ValueError("Publisher migration evidence does not cover every final original-key native client.")
        verified = []
        for item in migrations:
            platform = item["platform"]
            result = json.loads((directory / ("publisher-migration-" + platform + ".json")).read_text(encoding="utf-8-sig"))
            validate_migration_result(result, platform, version, allow_wow64=item["execution_mode"] == "wow64_compatibility")
            if result.get("old_portable_sha256") != item["sha256"]:
                raise ValueError("Publisher migration used different old published client bytes.")
            if (result.get("update_sha256") != sha256_file(directory / update_asset(acceptance_version(version), platform))
                    or result["trust_handoff"]["production_update_sha256"] != sha256_file(directory / update_asset(version, platform))):
                raise ValueError("Publisher migration authenticated different production or acceptance-only update bytes.")
            verified.append(result)
        combined.update(schema=2, publisher_migrations=verified, expected_migration_count=len(migrations),
                        legacy_trust_chain_preserved=True, acceptance_only_version=acceptance_version(version))
    return combined


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("version")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = collect(args.directory, args.version)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("passed", "to_version", "expected_client_count")}))
