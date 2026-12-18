// Shared with the small native coordination probe. The released desktop uses
// this name before starting its private engine. Preserve path case and UTF-8.
var
  DesktopInstallationGate: UINT_PTR;

function DesktopCreateMutex(Attributes: UINT_PTR; InitialOwner: Boolean; Name: String): UINT_PTR;
  external 'CreateMutexW@kernel32.dll stdcall';
function DesktopCloseHandle(Handle: UINT_PTR): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function DesktopInstanceName(DataDirectory: String): String;
begin
  Result := 'Local\GetItTaxed.Desktop.' + Uppercase(GetSHA256OfString(Utf8Encode(DataDirectory)));
end;

procedure ReleaseDesktopInstallationGate;
begin
  if DesktopInstallationGate <> 0 then
  begin
    DesktopCloseHandle(DesktopInstallationGate);
    DesktopInstallationGate := 0;
  end;
end;

function AcquireDesktopInstallationGate(DataDirectory: String): String;
var
  Error: Integer;
begin
  Result := '';
  if DesktopInstallationGate <> 0 then Exit;
  // The desktop tests whether this named object already exists; keeping this
  // handle prevents another cooperating desktop from starting during setup.
  // No ownership wait, on-disk lock, or persistent setting is introduced.
  DesktopInstallationGate := DesktopCreateMutex(0, False, DesktopInstanceName(DataDirectory));
  Error := DLLGetLastError;
  if DesktopInstallationGate = 0 then
    Result := 'The installer could not coordinate access to your audit history. Close Get It Taxed and retry before installing.'
  else if Error = 183 then
  begin
    ReleaseDesktopInstallationGate;
    Result := 'Close Get It Taxed before installing the update. If it is running in the notification area, right-click its icon and choose Exit. Your application and audit data have not been changed.';
  end;
end;
