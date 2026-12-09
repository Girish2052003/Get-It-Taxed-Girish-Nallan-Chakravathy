; Executable native API probe only. No application/data directory is installed.
; The caller holds the Unicode sample's mutex with the actual .NET API.
#ifndef OutputDir
  #error OutputDir is required for the isolated probe.
#endif
#ifndef EvidencePath
  #error EvidencePath is required for the isolated probe.
#endif

[Setup]
AppName=Get It Taxed desktop coordination probe
AppVersion=0.0.0
DefaultDirName={tmp}\GetItTaxed-Coordination-Probe
CreateAppDir=no
Uninstallable=no
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename=desktop-coordination-probe

[Code]
#include "desktop-instance.iss"

function InitializeSetup: Boolean;
var
  PlainPath, UnicodePath, Problem, PlainName, UnicodeName: String;
  OtherHandle: UINT_PTR;
  Error: Integer;
begin
  Result := False;  // A probe never proceeds to installation.
  PlainPath := 'C:\Synthetic Coordination\Anna\GetItTaxed';
  UnicodePath := 'C:\Synthetic Coordination\Ånna-東京\GetItTaxed';
  PlainName := DesktopInstanceName(PlainPath);
  UnicodeName := DesktopInstanceName(UnicodePath);
  Problem := AcquireDesktopInstallationGate(UnicodePath);
  if Pos('Close Get It Taxed before installing', Problem) <> 1 then
    RaiseException('The actual .NET Unicode mutex did not block the compiled production gate.');
  if DesktopInstallationGate <> 0 then
    RaiseException('An existing desktop handle was incorrectly retained by the installer.');
  Problem := AcquireDesktopInstallationGate(PlainPath);
  if (Problem <> '') or (DesktopInstallationGate = 0) then
    RaiseException('The installer could not retain its isolated desktop gate.');
  OtherHandle := DesktopCreateMutex(0, False, PlainName);
  Error := DLLGetLastError;
  if OtherHandle <> 0 then DesktopCloseHandle(OtherHandle);
  if (OtherHandle = 0) or (Error <> 183) then
    RaiseException('A concurrent desktop would not see the retained installer gate.');
  ReleaseDesktopInstallationGate;
  OtherHandle := DesktopCreateMutex(0, False, PlainName);
  Error := DLLGetLastError;
  if OtherHandle <> 0 then DesktopCloseHandle(OtherHandle);
  if (OtherHandle = 0) or (Error = 183) then
    RaiseException('The installer gate was not released after its owned handle closed.');
  if not SaveStringToFile('{#EvidencePath}',
    '{"passed":true,"unicode_mutex_refused":true,"owned_handle_released":true,' +
    '"ascii_digest":"' + Copy(PlainName, Length(PlainName) - 63, 64) + '",' +
    '"unicode_digest":"' + Copy(UnicodeName, Length(UnicodeName) - 63, 64) + '"}', False) then
    RaiseException('The isolated desktop coordination receipt could not be written.');
end;

procedure DeinitializeSetup;
begin
  ReleaseDesktopInstallationGate;
end;
