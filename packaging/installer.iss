#ifndef AppVersion
  #define AppVersion "0.3.0"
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
; ISCC /D values are strings; convert numeric feature switches explicitly.
#if (AppArchitecture != "x64") && (AppArchitecture != "arm64")
  #error AppArchitecture must be x64 or arm64.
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
ArchitecturesAllowed=x64os arm64
ArchitecturesInstallIn64BitMode=x64os arm64
MinVersion=10.0.17763
OutputBaseFilename=GetItTaxed-{#AppVersion}-Setup
#elif AppArchitecture == "arm64"
ArchitecturesAllowed=arm64
ArchitecturesInstallIn64BitMode=arm64
MinVersion=10.0.22621
OutputBaseFilename=GetItTaxed-{#AppVersion}-Windows-arm64-Setup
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
WizardStyle=modern
DisableProgramGroupPage=yes
UninstallDisplayName=Get It Taxed
UninstallDisplayIcon={app}\app\GetItTaxed.Desktop.exe
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: checkedonce

[InstallDelete]
; Only a positively identified installation can have its PROGRAM subtree
; replaced. Never delete {app} itself or the separate user-data directory.
Type: filesandordirs; Name: "{app}\app"; Check: ReplaceOwnedApplication
Type: filesandordirs; Name: "{app}\rollback"; Check: ChangingArchitecture
Type: filesandordirs; Name: "{app}\rollback-failed"; Check: ChangingArchitecture
Type: filesandordirs; Name: "{app}\.failed-update"; Check: ChangingArchitecture
Type: filesandordirs; Name: "{app}\.update-staging"; Check: ChangingArchitecture

[Files]
#if Int(UniversalInstaller)
Source: "{#X64SourceDir}\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs; Check: InstallX64
Source: "{#X64SourceDir}\..\GetItTaxed.Launcher.exe"; DestDir: "{app}"; Flags: ignoreversion; Check: InstallX64
Source: "{#X64SourceDir}\..\manifest.json"; DestDir: "{app}"; DestName: "package-manifest.json"; Flags: ignoreversion; Check: InstallX64
Source: "{#Arm64SourceDir}\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs; Check: InstallArm64
Source: "{#Arm64SourceDir}\..\GetItTaxed.Launcher.exe"; DestDir: "{app}"; Flags: ignoreversion; Check: InstallArm64
Source: "{#Arm64SourceDir}\..\manifest.json"; DestDir: "{app}"; DestName: "package-manifest.json"; Flags: ignoreversion; Check: InstallArm64
#else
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

var
  RequestedArchitecture: String;
  PayloadArchitecture: String;
  PreviousArchitecture: String;
  OwnedApplication: Boolean;
  ArchitecturePage: TInputOptionWizardPage;
  NativeChoiceIndex: Integer;
  CompatibilityChoiceIndex: Integer;

function GetFileAttributesW(FileName: String): Cardinal;
  external 'GetFileAttributesW@kernel32.dll stdcall';

function NativeArchitecture: String;
begin
  case ProcessorArchitecture of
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
    Result := 'Get It Taxed supports Windows x64 and Windows ARM64. 32-bit Windows, ARM32, RISC-V and unrecognized architectures are not supported.'
  else if (Architecture <> 'x64') and (Architecture <> 'arm64') then
    Result := 'Choose automatic, x64, or ARM64 architecture. This installer has no 32-bit, ARM32, or RISC-V application.'
#if !Int(UniversalInstaller)
  else if Architecture <> '{#AppArchitecture}' then
    Result := 'This installer contains only the {#AppArchitecture} application. Use the universal Get It Taxed installer to choose a different supported build.'
#endif
  else if (Architecture = 'arm64') and (NativeArchitecture <> 'arm64') then
    Result := 'The ARM64 application requires ARM64 Windows. Choose automatic or x64 on this computer.'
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
#if Int(UniversalInstaller)
  Introduction := 'Get It Taxed can select the application that matches this computer. The compatible manual choices below are optional.';
  NativeProblem := ArchitectureProblem(NativeArchitecture);
  if NativeProblem <> '' then
    Introduction := NativeProblem + ' Select the x64 compatibility application explicitly to continue, or install the required Windows updates.';
  ArchitecturePage := CreateInputOptionPage(wpWelcome, 'Application architecture',
    'Automatic selection is recommended',
    Introduction, True, False);
  ArchitecturePage.Add('Automatically select the native application (recommended)');
  NativeChoiceIndex := ArchitecturePage.Add('Windows ' + Uppercase(NativeArchitecture) + ' native application');
#if Int(AllowX64OnArm64)
  if (NativeArchitecture = 'arm64') and IsX64Compatible then
    CompatibilityChoiceIndex := ArchitecturePage.Add('Windows x64 compatibility application (runs through Windows emulation)');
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
    RequestedArchitecture := 'x64';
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

function IsOwnedInstallation(Directory: String): Boolean;
var
  Marker, RecordedRoot, RegisteredRoot: String;
begin
  Marker := AddBackslash(Directory) + 'GetItTaxed.installation.ini';
  RecordedRoot := GetIniString('Installation', 'Root', '', Marker);
  Result := (GetIniString('Installation', 'ProductId', '', Marker) = ProductId) and
    (RecordedRoot <> '') and SameDirectory(RecordedRoot, Directory);
  if not Result then
    if RegQueryStringValue(HKCU64, UninstallKey, 'Inno Setup: App Path', RegisteredRoot) then
      Result := SameDirectory(RegisteredRoot, Directory) and
        FileExists(AddBackslash(Directory) + 'GetItTaxed.Launcher.exe') and
        FileExists(AddBackslash(Directory) + 'app\engine\getittaxed\__init__.py');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Directory, DataDirectory: String;
  Value: AnsiString;
begin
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
  if OwnedApplication then
  begin
    if LoadStringFromFile(AddBackslash(Directory) + 'app\engine\getittaxed\release-platform.txt', Value) then
      PreviousArchitecture := Trim(Value)
    else PreviousArchitecture := 'win-x64';  // Releases before architecture markers contained only x64.
  end;
  Log('GetItTaxed selected payload: win-' + PayloadArchitecture + '; native Windows: ' + NativeArchitecture);
end;

function ReplaceOwnedApplication: Boolean;
begin
  Result := OwnedApplication;
end;

function ChangingArchitecture: Boolean;
begin
  Result := OwnedApplication and (PreviousArchitecture <> 'win-' + PayloadArchitecture);
end;

function InstallX64: Boolean;
begin
  Result := PayloadArchitecture = 'x64';
end;

function InstallArm64: Boolean;
begin
  Result := PayloadArchitecture = 'arm64';
end;
