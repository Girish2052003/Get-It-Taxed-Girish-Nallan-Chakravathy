function Get-CrtSubjectIdentity($subjectName) {
    # Read the actual X.500 attributes; do not trust a substring such as an
    # organization-looking value embedded inside a quoted common name.
    $identity = [ordered]@{ common_names = @(); organizations = @(); unsupported_multi_value = $false }
    foreach ($relativeName in $subjectName.EnumerateRelativeDistinguishedNames()) {
        if ($relativeName.HasMultipleElements) {
            $identity.unsupported_multi_value = $true
            continue
        }
        $oid = $relativeName.GetSingleElementType().Value
        if ($oid -eq '2.5.4.3') { $identity.common_names += $relativeName.GetSingleElementValue() }
        if ($oid -eq '2.5.4.10') { $identity.organizations += $relativeName.GetSingleElementValue() }
    }
    return [PSCustomObject]$identity
}

function Test-CrtMicrosoftPublisher([string]$SignatureStatus, $Identity) {
    $knownNames = @('Microsoft Corporation', 'Microsoft Windows Software Compatibility Publisher')
    return [bool]($SignatureStatus -ceq 'Valid' -and $Identity -and
        -not $Identity.unsupported_multi_value -and $Identity.organizations.Count -eq 1 -and
        $Identity.organizations[0] -ceq 'Microsoft Corporation' -and
        $Identity.common_names.Count -eq 1 -and $knownNames -ccontains $Identity.common_names[0])
}
