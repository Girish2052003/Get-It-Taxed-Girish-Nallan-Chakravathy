"""Reconcile submitted platform observations with local private tests. This never approves publication."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

MAC = frozenset({
    'test_hardware_discovery.HardwareDiscoveryTests.test_actual_macos_memory_and_metal_enumeration',
    'test_posix_architecture_updates.NativeIdentityTests.test_actual_macos_cpu_and_translation_queries_establish_native_identity',
    'test_system_paths.SystemPathTests.test_actual_macos_temporary_memory_roundtrip_uses_canonical_directory',
})
PRIVATE = frozenset({
    'test_compiler_v2.Compiler.test_private_master_budget',
    'test_deterministic_legacy_characterization.LegacyCharacterization.test_optional_private_characterization_reproduces_recorded_observations',
    'test_legacy_credit_payment_recipes.ReviewedOriginalCreditPaymentTests.test_reviewed_original_probe_reproduces_without_importing_private_application',
    'test_legacy_margin_cost_characterization.OriginalMarginCostCharacterization.test_original_probe_reproduces_without_importing_private_application',
    'test_legacy_stock_expiry_recipes.OriginalStockExpiryTests.test_original_probe_reproduces_without_importing_private_application',
})


def require(condition, message):
    if not condition:
        raise ValueError(message)


def summarize(matrix, central, macs, private):
    """Keep per-host status and missing tests. Never replace a failure with a pass."""
    source = central['source']
    require(source['git_head'] == matrix['commit'] and source['bundle_sha256'] == matrix['source_sha256'],
            'Mismatched installed and central sources')
    statuses = {t['id']: t['status'] for t in central['tests']}
    population = set(statuses)
    native = matrix['platform_test_inventory']
    require(len(population) == len(central['tests']) == central['tests_run'] == native['discovered']
            and central['status'] == 'passed' and set(statuses.values()) <= {'passed', 'skipped'},
            'Unexpected central outcomes')
    skipped = {k for k, s in statuses.items() if s == 'skipped'}
    require(len(skipped) == central['skipped'], 'Skipped count mismatch')
    require(set(native['per_platform']) == {'win-x64', 'win-arm64', 'win-x86', 'linux-x64', 'linux-arm64'},
            'Every Windows and Linux platform is required')
    missing = set(population)
    host_skips = {}
    for host, result in native['per_platform'].items():
        ids = set(result['skipped'])
        counts = result['counts']
        require(ids <= population and set(counts) <= {'passed', 'skipped'}
                and counts.get('skipped', 0) == len(ids) and counts['passed'] == len(population) - len(ids),
                'Unexpected platform outcomes')
        host_skips[host] = sorted(ids)
        missing &= ids
    require(sorted(missing) == native['no_host_pass']
            and native['passed_on_one_or_more_targets'] == len(population) - len(missing),
            'Installed coverage mismatch')
    require(len(macs) == 2 and {m['architecture'] for m in macs} == {'arm64', 'x86_64'},
            'Require one macOS observation from each architecture')
    for item in macs:
        require(item['source'] == matrix['commit'] and item['bundle_sha256'] == matrix['source_sha256']
                and item['os'].startswith('macOS-') and ('-' + item['architecture'] + '-') in item['os']
                and sorted(item['passed']) == sorted(MAC), 'Stale or incomplete macOS results')
    require(sorted(private) == sorted(PRIVATE) and PRIVATE | MAC <= population, 'Private or native cases differ')
    unresolved = (missing & skipped) - (PRIVATE | MAC)
    return {
        'commit': matrix['commit'], 'run': matrix['run'], 'source_sha256': matrix['source_sha256'],
        'discovered': len(population), 'passed_at_least_once': len(population) - len(unresolved),
        'no_passing_observation': sorted(unresolved), 'platform_skips': host_skips, 'central_skips': sorted(skipped),
        'native_union_count': len(population) - len(missing), 'additional_from_central': sorted(missing - skipped),
        'private_passes': sorted(private), 'macos_passes': {m['architecture']: sorted(m['passed']) for m in macs},
        'publication_allowed': False,
        'scope': 'Distinct passing observations only. Every original skip and independent release condition remains in force.'
    }


def run_private():
    class Observed(unittest.TestResult):
        def __init__(self):
            super().__init__()
            self.passed = []

        def addSuccess(self, test):
            super().addSuccess(test)
            self.passed.append(test.id())

    result = Observed()
    loader = unittest.TestLoader()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        suite = loader.loadTestsFromNames(sorted(PRIVATE))
        suite.run(result)
    require(not loader.errors and result.wasSuccessful() and not result.skipped and not result.expectedFailures
            and result.testsRun == len(PRIVATE) and sorted(result.passed) == sorted(PRIVATE),
            'Private fixtures unavailable or verification unsuccessful')
    return result.passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--run', required=True)
    parser.add_argument('--mac', type=Path, nargs=2, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    # Invoke from an already trusted checkout, including a frozen candidate.
    root = Path.cwd()
    require(subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() == args.commit,
            'Run from the original trusted candidate checkout')
    sys.path[:0] = [str(root / name) for name in ('scripts', 'engine', 'engine/tests')]
    from source_identity import capture, sha256, ROOT
    from verify_v07_matrix import review
    from verify_v06_requirements import load
    require(ROOT == root, 'The verifier and candidate checkout must agree')
    current = capture()
    matrix = review(args.directory, args.commit, args.run)
    require(matrix == load(args.directory / 'Installed-assessment' / 'installed-assessment.json'),
            'The installed comparison was not reproduced')
    central = load(args.directory / 'V06-requirements-validation' / 'engine-tests.json')
    require(central['source'] == current, 'Unexpected central checkout')
    mac_data = [p.read_bytes() for p in args.mac]
    keys = ('GETITTAXED_REVIEWED_LEGACY_SOURCE', 'GIT_TAXED_PRIVATE_TEMPLATE')
    require(all(os.environ.get(key) for key in keys), 'Supply the authorized fixtures locally')
    fingerprints = {key: sha256(os.environ[key]) for key in keys}
    report = summarize(matrix, central, [json.loads(b) for b in mac_data], run_private())
    require(current == capture() and fingerprints == {key: sha256(os.environ[key]) for key in keys},
            'Inputs changed while reviewing results')
    report['mac_receipts_sha256'] = sorted(hashlib.sha256(b).hexdigest() for b in mac_data)
    report['review_script_sha256'] = sha256(__file__)
    args.output.write_text(json.dumps(report, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    print(report['passed_at_least_once'], 'of', report['discovered'], 'test IDs observed passing')
    return 2 if report['no_passing_observation'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
