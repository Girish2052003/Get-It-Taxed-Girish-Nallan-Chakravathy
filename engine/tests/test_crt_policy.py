"""Publisher policy tests; synthetic statuses do not stand in for Windows trust."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class CrtPublisherPolicyTests(unittest.TestCase):
    def setUp(self):
        self.pwsh = os.environ.get("GETITTAXED_TEST_PWSH") or shutil.which("pwsh")
        if not self.pwsh:
            if os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true":
                self.fail("Windows CI must execute the PowerShell publisher policy checks.")
            self.skipTest("PowerShell is unavailable on this development host.")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.repository = Path(__file__).resolve().parents[2]

    def run_powershell(self, text):
        script = self.directory / "check.ps1"
        script.write_text(text, encoding="utf-8")
        result = subprocess.run([self.pwsh, "-NoLogo", "-NoProfile", "-File", str(script)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_known_microsoft_signers_require_valid_status_and_exact_der_organization(self):
        policy = str(self.repository / "packaging/crt-policy.ps1").replace("'", "''")
        self.run_powershell(". '" + policy + "'\n" + r'''
$ErrorActionPreference = 'Stop'
$cases = @(
    @{ status='Valid'; subject='CN=Microsoft Corporation, O=Microsoft Corporation'; expected=$true },
    @{ status='Valid'; subject='CN=Microsoft Windows Software Compatibility Publisher, O=Microsoft Corporation'; expected=$true },
    @{ status='HashMismatch'; subject='CN=Microsoft Corporation, O=Microsoft Corporation'; expected=$false },
    @{ status='NotTrusted'; subject='CN=Microsoft Windows Software Compatibility Publisher, O=Microsoft Corporation'; expected=$false },
    @{ status='Valid'; subject='CN=Microsoft Corporation, O=Unrelated Company'; expected=$false },
    @{ status='Valid'; subject='CN=Unrelated Publisher, O=Microsoft Corporation'; expected=$false },
    @{ status='Valid'; subject='CN=Microsoft Corporation, O=Microsoft Corporation, O=Unrelated Company'; expected=$false },
    @{ status='Valid'; subject='CN="O=Microsoft Corporation", O=Unrelated Company'; expected=$false },
    @{ status='Valid'; subject='O=Microsoft Corporation'; expected=$false }
)
foreach ($case in $cases) {
    $name = [Security.Cryptography.X509Certificates.X500DistinguishedName]::new($case.subject)
    $identity = Get-CrtSubjectIdentity $name
    if ((Test-CrtMicrosoftPublisher $case.status $identity) -ne $case.expected) {
        throw ('Publisher identity policy disagrees with case: ' + $case.subject + ' / ' + $case.status)
    }
}
''')

    def test_copy_requires_complete_payload_proof_before_inspection(self):
        checker = str(self.repository / "packaging/check-crt.ps1").replace("'", "''")
        target = str(self.directory / "target").replace("'", "''")
        evidence = str(self.directory / "rejected.json").replace("'", "''")
        self.run_powershell("""
$failed = $false
try { & '""" + checker + "' -Architecture arm64 -DestinationDirectory '" + target + "' -EvidencePath '" + evidence + "' } catch { $failed = $true }\n" + """
if (-not $failed) { throw 'Copy was allowed without complete payload import proof.' }
""" + "$receipt = Get-Content -Raw '" + evidence + "' | ConvertFrom-Json\n" + """
if ($receipt.passed -or -not (($receipt.errors -join ';') -match 'complete packaged payload')) {
    throw 'Missing explicit payload proof rejection receipt.'
}
""")


if __name__ == "__main__":
    unittest.main()
