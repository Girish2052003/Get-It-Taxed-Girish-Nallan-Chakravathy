#ifndef AppVersion
  #define AppVersion "0.8.0"
#endif
#ifndef UniversalInstaller
  #define UniversalInstaller 0
#endif
#ifndef AppArchitecture
  #define AppArchitecture "x64"
#endif
#ifndef AllowX64OnArm64
  #define AllowX64OnArm64 0
#endif
#ifndef IncludeX86
  #define IncludeX86 0
#endif
; ISCC /D values are strings; convert numeric feature switches explicitly.
#if (AppArchitecture != "x64") && (AppArchitecture != "arm64") && (AppArchitecture != "x86")
  #error AppArchitecture must be x86, x64, or arm64.
#endif

[Setup]
AppId={{27643427-A3F1-4DA6-9D66-30211152B70C}
AppName=Get It Taxed
AppVersion={#AppVersion}
AppPublisher=Girish Nallan Chakravathy
AppPublisherURL=https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy
DefaultDirName={localappdata}\Programs\Get It Taxed
DefaultGroupName=Get It Taxed
PrivilegesRequired=lowest
#if Int(UniversalInstaller)
  #if Int(IncludeX86)
ArchitecturesAllowed=x86os x64os arm64
  #else
ArchitecturesAllowed=x64os arm64
  #endif
ArchitecturesInstallIn64BitMode=x64os arm64
MinVersion=10.0.17763
OutputBaseFilename=GetItTaxed-{#AppVersion}-Setup
#elif AppArchitecture == "arm64"
ArchitecturesAllowed=arm64
ArchitecturesInstallIn64BitMode=arm64
MinVersion=10.0.22621
OutputBaseFilename=GetItTaxed-{#AppVersion}-Windows-arm64-Setup
#elif AppArchitecture == "x86"
ArchitecturesAllowed=x86os x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.17763
OutputBaseFilename=GetItTaxed-{#AppVersion}-Windows-x86-Setup
#else
  #if Int(AllowX64OnArm64)
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
  #else
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
  #endif
MinVersion=10.0.17763
OutputBaseFilename=GetItTaxed-{#AppVersion}-Windows-x64-Setup
#endif
OutputDir={#OutputDir}
Compression=lzma2
SolidCompression=yes
SetupIconFile=..\branding\GetItTaxed.ico
DisableWelcomePage=no
#if Ver >= 0x06060000
; Follow the Windows appearance. Keep the high-resolution artwork in both modes.
WizardStyle=modern dynamic windows11
WizardImageFile=..\branding\Wizard.png
WizardImageFileDynamicDark=..\branding\Wizard.png
WizardSmallImageFile=..\branding\GetItTaxed.png
WizardSmallImageFileDynamicDark=..\branding\GetItTaxed.png
#else
WizardStyle=modern
WizardImageFile=..\branding\Wizard.bmp
WizardSmallImageFile=..\branding\WizardSmall.bmp
#endif
DisableProgramGroupPage=yes
UninstallDisplayName=Get It Taxed
UninstallDisplayIcon={app}\app\GetItTaxed.Desktop.exe
CloseApplications=yes
RestartApplications=no

[Messages]
WelcomeLabel1=Welcome to [name]
WelcomeLabel2=Set up [name/ver] to check your files, explore trends and run audits on this computer.%n%nIf the app is already open, finish any audit and close it before you continue.
FinishedHeadingLabel=[name] is ready
FinishedLabel=Start in Workspace. Add a spreadsheet and ask a question, or choose New audit to try the example.
FinishedLabelNoIcons=Start in Workspace. Add a spreadsheet and ask a question, or choose New audit to try the example.

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: checkedonce

[InstallDelete]
; Only a positively identified installation can have its PROGRAM subtree
; replaced. Never delete {app} itself or the separate user-data directory.
Type: filesandordirs; Name: "{app}\app"; Check: ReplaceOwnedApplication
Type: filesandordirs; Name: "{app}\rollback"; Check: ChangingRecoveryIdentity
Type: filesandordirs; Name: "{app}\rollback-failed"; Check: ChangingRecoveryIdentity
Type: filesandordirs; Name: "{app}\.failed-update"; Check: ChangingRecoveryIdentity
Type: filesandordirs; Name: "{app}\.update-staging"; Check: ChangingRecoveryIdentity

[Files]
#if Int(UniversalInstaller)
Source: "{#X64SourceDir}\engine\getittaxed\release-public-key.txt"; DestName: "installer-publisher-key.txt"; Flags: dontcopy
Source: "{#X64SourceDir}\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs; Check: InstallX64
Source: "{#X64SourceDir}\..\GetItTaxed.Launcher.exe"; DestDir: "{app}"; Flags: ignoreversion; Check: InstallX64
Source: "{#X64SourceDir}\..\manifest.json"; DestDir: "{app}"; DestName: "package-manifest.json"; Flags: ignoreversion; Check: InstallX64
Source: "{#Arm64SourceDir}\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs; Check: InstallArm64
Source: "{#Arm64SourceDir}\..\GetItTaxed.Launcher.exe"; DestDir: "{app}"; Flags: ignoreversion; Check: InstallArm64
Source: "{#Arm64SourceDir}\..\manifest.json"; DestDir: "{app}"; DestName: "package-manifest.json"; Flags: ignoreversion; Check: InstallArm64
  #if Int(IncludeX86)
Source: "{#X86SourceDir}\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs; Check: InstallX86
Source: "{#X86SourceDir}\..\GetItTaxed.Launcher.exe"; DestDir: "{app}"; Flags: ignoreversion; Check: InstallX86
Source: "{#X86SourceDir}\..\manifest.json"; DestDir: "{app}"; DestName: "package-manifest.json"; Flags: ignoreversion; Check: InstallX86
  #endif
#else
Source: "{#SourceDir}\engine\getittaxed\release-public-key.txt"; DestName: "installer-publisher-key.txt"; Flags: dontcopy
Source: "{#SourceDir}\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceDir}\..\GetItTaxed.Launcher.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\..\manifest.json"; DestDir: "{app}"; DestName: "package-manifest.json"; Flags: ignoreversion
#endif

[INI]
Filename: "{app}\GetItTaxed.installation.ini"; Section: "Installation"; Key: "ProductId"; String: "27643427-A3F1-4DA6-9D66-30211152B70C"; Flags: uninsdeleteentry
Filename: "{app}\GetItTaxed.installation.ini"; Section: "Installation"; Key: "Root"; String: "{app}"; Flags: uninsdeleteentry uninsdeletesectionifempty

[Icons]
Name: "{group}\Get It Taxed"; Filename: "{app}\GetItTaxed.Launcher.exe"; WorkingDir: "{app}"; IconFilename: "{app}\app\GetItTaxed.Desktop.exe"
Name: "{autodesktop}\Get It Taxed"; Filename: "{app}\GetItTaxed.Launcher.exe"; WorkingDir: "{app}"; IconFilename: "{app}\app\GetItTaxed.Desktop.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\GetItTaxed.Launcher.exe"; Description: "Open Get It Taxed"; Flags: nowait postinstall skipifsilent

[Code]
const
  ProductId = '27643427-A3F1-4DA6-9D66-30211152B70C';
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{27643427-A3F1-4DA6-9D66-30211152B70C}_is1';
  InvalidFileAttributes = $FFFFFFFF;
  ReparsePointAttribute = $400;
  LegacyIndexMessage = 'Retained legacy audit indexes require the 64-bit historical source reader. Keep or restore an x64 or ARM64 Get It Taxed application. This x86 choice has not changed your application or audit data.';
  LegacyIndexScanMessage = 'The installer could not check compatibility of your retained audit history. Keep the recommended 64-bit application, or close Get It Taxed and retry. Your application and audit data have not been changed.';

type
  TLegacyFindData = record
    Attributes: Cardinal;
    CreationTime, AccessTime, WriteTime: TFileTime;
    SizeHigh, SizeLow, Reserved0, Reserved1: Cardinal;
    FileName: array[0..259] of Char;
    AlternateName: array[0..13] of Char;
    ReservedTail: array[0..15] of Byte;
  end;

var
  RequestedArchitecture: String;
  PayloadArchitecture: String;
  PreviousArchitecture: String;
  OwnedApplication: Boolean;
  PublisherTrustChanges: Boolean;
  ArchitecturePage: TInputOptionWizardPage;
  NativeChoiceIndex: Integer;
  CompatibilityChoiceIndex: Integer;
  CompatibilityArchitecture: String;

#include "desktop-instance.iss"

function GetFileAttributesW(FileName: String): Cardinal;
  external 'GetFileAttributesW@kernel32.dll stdcall';

function LegacyFindFirst(FileName: String; var Found: TLegacyFindData): UINT_PTR;
  external 'FindFirstFileW@kernel32.dll stdcall';
function LegacyFindNext(Handle: UINT_PTR; var Found: TLegacyFindData): Boolean;
  external 'FindNextFileW@kernel32.dll stdcall';
function LegacyFindClose(Handle: UINT_PTR): Boolean;
  external 'FindClose@kernel32.dll stdcall';
function LegacyScanTicks: Cardinal;
  external 'GetTickCount@kernel32.dll stdcall';

function NativeArchitecture: String;
begin
  case ProcessorArchitecture of
    paX86: Result := 'x86';
    paX64: Result := 'x64';
    paArm64: Result := 'arm64';
  else
    Result := 'unsupported';
  end;
end;

function ResolveArchitecture(Requested: String): String;
begin
  if Requested = 'auto' then
  begin
#if Int(UniversalInstaller)
    Result := NativeArchitecture;
#else
    Result := '{#AppArchitecture}';
#endif
  end
  else Result := Requested;
end;

function ArchitectureProblem(Architecture: String): String;
var
  Version: TWindowsVersion;
begin
  Result := '';
  if NativeArchitecture = 'unsupported' then
    Result := 'This installer requires recognized Windows x86, x64, or ARM64 architecture. ARM32, RISC-V and unrecognized architectures are not supported.'
  else if (Architecture <> 'x64') and (Architecture <> 'arm64') and (Architecture <> 'x86') then
    Result := 'Choose automatic, x86, x64, or ARM64 architecture. This installer has no ARM32 or RISC-V application.'
#if Int(UniversalInstaller) && !Int(IncludeX86)
  else if Architecture = 'x86' then
    Result := 'This installer does not contain the Windows x86 application.'
#endif
#if !Int(UniversalInstaller)
  else if Architecture <> '{#AppArchitecture}' then
    Result := 'This installer contains only the {#AppArchitecture} application. Use the universal Get It Taxed installer to choose a different supported build.'
#endif
  else if (Architecture = 'arm64') and (NativeArchitecture <> 'arm64') then
    Result := 'The ARM64 application requires ARM64 Windows. Choose automatic or x64 on this computer.'
  else if (Architecture <> 'x86') and (NativeArchitecture = 'x86') then
    Result := 'This computer runs 32-bit Windows and requires the x86 application.'
  else if (Architecture = 'x86') and (NativeArchitecture = 'arm64') then
    Result := 'This release supports x86 on 32-bit or x64 Windows. Choose the native ARM64 application on this computer.'
  else if (Architecture = 'x64') and (NativeArchitecture = 'arm64') then
  begin
#if Int(AllowX64OnArm64)
    if not IsX64Compatible then
      Result := 'The x64 compatibility application requires Windows 11 with x64 emulation support.';
#else
    Result := 'This release has not enabled the x64 compatibility application on ARM64. Choose the native ARM64 application.';
#endif
  end;
  if (Result = '') and (Architecture = 'arm64') then
  begin
    GetWindowsVersionEx(Version);
    if (Version.Major < 10) or ((Version.Major = 10) and (Version.Build < 22621)) then
      Result := 'The native ARM64 application requires Windows 11 version 22H2 or newer.'
    else if not IsDotNetInstalled(net481, 0) then
      Result := 'The native ARM64 startup component requires Windows .NET Framework 4.8.1. Install the Windows updates for this computer before continuing.';
  end;
end;

function InitializeSetup: Boolean;
var
  Problem: String;
begin
  RequestedArchitecture := Lowercase(ExpandConstant('{param:ARCH|auto}'));
  PayloadArchitecture := ResolveArchitecture(RequestedArchitecture);
  Problem := ArchitectureProblem(PayloadArchitecture);
  Result := Problem = '';
#if Int(UniversalInstaller) && Int(AllowX64OnArm64)
  // An interactive user may explicitly choose the compatible x64 build when
  // the native ARM64 prerequisite is missing. Do not change auto selection or
  // permit silent installs to fall back to emulation.
  if not Result and (RequestedArchitecture = 'auto') and not WizardSilent and
    (NativeArchitecture = 'arm64') and (ArchitectureProblem('x64') = '') then
    Result := True;
#endif
  if not Result then
    SuppressibleMsgBox(Problem, mbCriticalError, MB_OK, IDOK);
end;

procedure InitializeWizard;
var
  Introduction, NativeProblem: String;
begin
  NativeChoiceIndex := -1;
  CompatibilityChoiceIndex := -1;
  CompatibilityArchitecture := '';
#if Int(UniversalInstaller)
  Introduction := 'Leave Automatic selected to use the best match for this computer. Choose another option only if you need a specific version.';
  NativeProblem := ArchitectureProblem(NativeArchitecture);
  if NativeProblem <> '' then
    Introduction := NativeProblem + ' Choose Windows x64 below to continue, or install the required Windows updates.';
  ArchitecturePage := CreateInputOptionPage(wpWelcome, 'Choose a version',
    'Which version of Get It Taxed would you like to install?',
    Introduction, True, False);
  ArchitecturePage.Add('Automatic (recommended)');
  NativeChoiceIndex := ArchitecturePage.Add('Windows ' + Uppercase(NativeArchitecture) + ' for this computer');
#if Int(AllowX64OnArm64)
  if (NativeArchitecture = 'arm64') and IsX64Compatible then
  begin
    CompatibilityChoiceIndex := ArchitecturePage.Add('Windows x64 in compatibility mode');
    CompatibilityArchitecture := 'x64';
  end;
#endif
#if Int(IncludeX86)
  if NativeArchitecture = 'x64' then
  begin
    CompatibilityChoiceIndex := ArchitecturePage.Add('Windows x86 (32-bit). Older audits may need the 64-bit version.');
    CompatibilityArchitecture := 'x86';
  end;
#endif
  ArchitecturePage.SelectedValueIndex := 0;
  if RequestedArchitecture <> 'auto' then
  begin
    if RequestedArchitecture = NativeArchitecture then
      ArchitecturePage.SelectedValueIndex := NativeChoiceIndex
    else if CompatibilityChoiceIndex >= 0 then
      ArchitecturePage.SelectedValueIndex := CompatibilityChoiceIndex;
  end;
#endif
end;

procedure ReadArchitectureChoice;
begin
#if Int(UniversalInstaller)
  if ArchitecturePage.SelectedValueIndex = 0 then
    RequestedArchitecture := 'auto'
  else if ArchitecturePage.SelectedValueIndex = NativeChoiceIndex then
    RequestedArchitecture := NativeArchitecture
  else if ArchitecturePage.SelectedValueIndex = CompatibilityChoiceIndex then
    RequestedArchitecture := CompatibilityArchitecture;
#endif
  PayloadArchitecture := ResolveArchitecture(RequestedArchitecture);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Problem: String;
begin
  Result := True;
#if Int(UniversalInstaller)
  if CurPageID = ArchitecturePage.ID then
  begin
    ReadArchitectureChoice;
    Problem := ArchitectureProblem(PayloadArchitecture);
    Result := Problem = '';
    if not Result then
      SuppressibleMsgBox(Problem, mbCriticalError, MB_OK, IDOK);
  end;
#endif
end;

function SameDirectory(Left, Right: String): Boolean;
begin
  Result := CompareText(RemoveBackslashUnlessRoot(ExpandFileName(Left)),
    RemoveBackslashUnlessRoot(ExpandFileName(Right))) = 0;
end;

function HasReparseAncestor(Directory: String): Boolean;
var
  Current, Parent: String;
  Attributes: Cardinal;
begin
  Result := False;
  Current := RemoveBackslashUnlessRoot(ExpandFileName(Directory));
  repeat
    Attributes := GetFileAttributesW(Current);
    if (Attributes <> InvalidFileAttributes) and ((Attributes and ReparsePointAttribute) <> 0) then
    begin
      Result := True;
      Exit;
    end;
    Parent := RemoveBackslashUnlessRoot(ExtractFileDir(Current));
    if Parent = Current then Exit;
    Current := Parent;
  until Current = '';
end;

function TreeContainsLink(Directory: String): Boolean;
var
  Found: TFindRec;
begin
  Result := False;
  if FindFirst(AddBackslash(Directory) + '*', Found) then
  begin
    try
      repeat
        if (Found.Name <> '.') and (Found.Name <> '..') then
        begin
          if (Found.Attributes and ReparsePointAttribute) <> 0 then
          begin
            Result := True;
            Exit;
          end;
          if (Found.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
            if TreeContainsLink(AddBackslash(Directory) + Found.Name) then
            begin
              Result := True;
              Exit;
            end;
        end;
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
  end;
end;

function DirectoryHasEntries(Directory: String): Boolean;
var
  Found: TFindRec;
begin
  Result := False;
  if FindFirst(AddBackslash(Directory) + '*', Found) then
  begin
    try
      repeat
        if (Found.Name <> '.') and (Found.Name <> '..') then
        begin
          Result := True;
          Exit;
        end;
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
  end;
end;

function LegacyScanExpired(Started: Cardinal): Boolean;
var
  Elapsed: Int64;
begin
  // Use only a 32-bit Windows API result for the short scan budget. The tick
  // count wraps; widen before subtracting and correct the elapsed value.
  Elapsed := Int64(LegacyScanTicks) - Int64(Started);
  if Elapsed < 0 then Elapsed := Elapsed + 4294967296;
  Result := Elapsed > 20000;
end;

function LegacyIndexProblem(Directory: String; Started: Cardinal; Depth: Integer): String;
var
  Found: TLegacyFindData;
  Handle: UINT_PTR;
  Name, Child: String;
  Attributes: Cardinal;
  Error, Index: Integer;
begin
  Result := '';
  if (Depth > 128) or LegacyScanExpired(Started) then
  begin
    Result := LegacyIndexScanMessage;
    Exit;
  end;
  Attributes := GetFileAttributesW(Directory);
  Error := DLLGetLastError;
  if Attributes = InvalidFileAttributes then
  begin
    if (Depth <> 0) or ((Error <> 2) and (Error <> 3)) then
      Result := LegacyIndexScanMessage;
    Exit;
  end;
  if ((Attributes and ReparsePointAttribute) <> 0) or
    ((Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0) then
  begin
    Result := LegacyIndexScanMessage;
    Exit;
  end;
  Handle := LegacyFindFirst(AddBackslash(Directory) + '*', Found);
  Error := DLLGetLastError;
  if Handle = UINT_PTR(-1) then
  begin
    if Error <> 2 then Result := LegacyIndexScanMessage;
    Exit;
  end;
  try
    repeat
      if LegacyScanExpired(Started) then
      begin
        Result := LegacyIndexScanMessage;
        Exit;
      end;
      Name := '';
      for Index := 0 to 259 do
      begin
        if Found.FileName[Index] = #0 then Break;
        Name := Name + Found.FileName[Index];
      end;
      if (Name <> '.') and (Name <> '..') then
      begin
        if (Found.Attributes and ReparsePointAttribute) <> 0 then
          Result := LegacyIndexScanMessage
        else if (Found.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
        begin
          Child := AddBackslash(Directory) + Name;
          Result := LegacyIndexProblem(Child, Started, Depth + 1);
        end
        else if CompareText(ExtractFileExt(Name), '.duckdb') = 0 then
          Result := LegacyIndexMessage;
        if Result <> '' then Exit;
      end;
      if not LegacyFindNext(Handle, Found) then
      begin
        Error := DLLGetLastError;
        if Error <> 18 then Result := LegacyIndexScanMessage;
        Exit;
      end;
    until False;
  finally
    LegacyFindClose(Handle);
  end;
end;

function IsOwnedInstallation(Directory: String): Boolean;
var
  Marker, RecordedRoot, RegisteredRoot: String;
begin
  Marker := AddBackslash(Directory) + 'GetItTaxed.installation.ini';
  RecordedRoot := GetIniString('Installation', 'Root', '', Marker);
  Result := (GetIniString('Installation', 'ProductId', '', Marker) = ProductId) and
    (RecordedRoot <> '') and SameDirectory(RecordedRoot, Directory);
  if not Result then
  begin
    RegisteredRoot := '';
    if IsWin64 then
      RegQueryStringValue(HKCU64, UninstallKey, 'Inno Setup: App Path', RegisteredRoot);
    if RegisteredRoot = '' then
      RegQueryStringValue(HKCU32, UninstallKey, 'Inno Setup: App Path', RegisteredRoot);
    if RegisteredRoot <> '' then
      Result := SameDirectory(RegisteredRoot, Directory) and
        FileExists(AddBackslash(Directory) + 'GetItTaxed.Launcher.exe') and
        FileExists(AddBackslash(Directory) + 'app\engine\getittaxed\__init__.py');
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Directory, DataDirectory: String;
  Value, PreviousPublisherKey, InstallerPublisherKey: AnsiString;
begin
  ReleaseDesktopInstallationGate;
  ReadArchitectureChoice;
  Result := ArchitectureProblem(PayloadArchitecture);
  if Result <> '' then Exit;
  Directory := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  DataDirectory := AddBackslash(ExpandConstant('{localappdata}\GetItTaxed'));
  if SameDirectory(Directory, ExpandConstant('{localappdata}')) or
    SameDirectory(Directory, ExpandConstant('{userappdata}')) or
    SameDirectory(Directory, ExpandConstant('{win}')) or
    SameDirectory(Directory, ExpandConstant('{sys}')) or
    (CompareText(Copy(AddBackslash(Directory), 1, Length(DataDirectory)), DataDirectory) = 0) or
    SameDirectory(Directory, ExtractFileDrive(Directory) + '\') then
  begin
    Result := 'Choose a dedicated program folder, separate from Windows and your Get It Taxed audit data.';
    Exit;
  end;
  if HasReparseAncestor(Directory) then
  begin
    Result := 'The installation folder may not contain or pass through filesystem links. Choose a regular program folder.';
    Exit;
  end;
  OwnedApplication := IsOwnedInstallation(Directory);
  if DirectoryHasEntries(Directory) and not OwnedApplication then
  begin
    Result := 'This folder contains files but is not a recorded Get It Taxed installation. Choose an empty program folder; its existing files have not been changed.';
    Exit;
  end;
  if TreeContainsLink(Directory) then
  begin
    Result := 'The installation folder contains filesystem links. Remove those links or choose a regular program folder.';
    Exit;
  end;
  if FileExists(AddBackslash(Directory) + 'update-transaction.json') then
  begin
    Result := 'An application update is still pending. Open Get It Taxed once to complete or recover that update, then run this installer again.';
    Exit;
  end;
  PreviousArchitecture := '';
  PublisherTrustChanges := False;
  if OwnedApplication then
  begin
    if LoadStringFromFile(AddBackslash(Directory) + 'app\engine\getittaxed\release-platform.txt', Value) then
      PreviousArchitecture := Trim(Value)
    else PreviousArchitecture := 'win-x64';  // Releases before architecture markers contained only x64.
    ExtractTemporaryFile('installer-publisher-key.txt');
    if not LoadStringFromFile(ExpandConstant('{tmp}\installer-publisher-key.txt'), InstallerPublisherKey) then
    begin
      Result := 'The trusted installer publisher identity is unavailable. Download this installer again from the publisher.';
      Exit;
    end;
    if not LoadStringFromFile(AddBackslash(Directory) + 'app\engine\getittaxed\release-public-key.txt', PreviousPublisherKey) then
    begin
      Result := 'The existing publisher identity is unavailable. Preserve this installation and use a separate program folder.';
      Exit;
    end;
    PublisherTrustChanges := Trim(PreviousPublisherKey) <> Trim(InstallerPublisherKey);
    if PublisherTrustChanges then
      Log('Explicit installer publisher trust handoff: replacing program recovery history; separate user appdata is retained.');
  end;
  // x86 has no DuckDB wheel. Preserve the existing reader and all commitments
  // instead of replacing it with an application that cannot reopen old runs.
  // This includes data retained after uninstall; an empty fresh setup is fine.
  if PayloadArchitecture = 'x86' then
  begin
    Result := AcquireDesktopInstallationGate(RemoveBackslashUnlessRoot(DataDirectory));
    if Result = '' then
    begin
      Log('GetItTaxed x86 desktop coordination acquired for the retained-history check.');
      if HasReparseAncestor(DataDirectory) then
        Result := LegacyIndexScanMessage
      else Result := LegacyIndexProblem(RemoveBackslashUnlessRoot(DataDirectory), LegacyScanTicks, 0);
    end;
    if Result <> '' then
    begin
      ReleaseDesktopInstallationGate;
      Log('GetItTaxed x86 history preflight: ' + Result);
      Exit;
    end;
    Log('GetItTaxed x86 history preflight: no retained legacy DuckDB index was found.');
  end;
  Log('GetItTaxed selected payload: win-' + PayloadArchitecture + '; native Windows: ' + NativeArchitecture);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  // BeforeInstall/Check exceptions do not reliably stop Inno installation.
  // Coordinate before the scan, keep the desktop absent through replacement,
  // then release before a successful install offers to launch the application.
  if CurStep = ssPostInstall then ReleaseDesktopInstallationGate;
end;

procedure DeinitializeSetup;
begin
  ReleaseDesktopInstallationGate;
end;

function ReplaceOwnedApplication: Boolean;
begin
  Result := OwnedApplication;
end;

function ChangingArchitecture: Boolean;
begin
  Result := OwnedApplication and (PreviousArchitecture <> 'win-' + PayloadArchitecture);
end;

function ChangingRecoveryIdentity: Boolean;
begin
  // An old-key rollback is not an update under the newly installed publisher.
  // Only program recovery directories are cleared. Settings, credentials,
  // models, audit history and sources live in the separate user-data folder.
  Result := ChangingArchitecture or (OwnedApplication and PublisherTrustChanges);
end;

function InstallX64: Boolean;
begin
  Result := PayloadArchitecture = 'x64';
end;

function InstallArm64: Boolean;
begin
  Result := PayloadArchitecture = 'arm64';
end;

function InstallX86: Boolean;
begin
  Result := PayloadArchitecture = 'x86';
end;
