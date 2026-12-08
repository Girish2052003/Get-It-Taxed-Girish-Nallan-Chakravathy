#ifndef AppVersion
  #define AppVersion "0.3.0"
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
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#OutputDir}
OutputBaseFilename=GetItTaxed-{#AppVersion}-Setup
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
[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceDir}\..\GetItTaxed.Launcher.exe"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{group}\Get It Taxed"; Filename: "{app}\GetItTaxed.Launcher.exe"; WorkingDir: "{app}"; IconFilename: "{app}\app\GetItTaxed.Desktop.exe"
Name: "{autodesktop}\Get It Taxed"; Filename: "{app}\GetItTaxed.Launcher.exe"; WorkingDir: "{app}"; IconFilename: "{app}\app\GetItTaxed.Desktop.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\GetItTaxed.Launcher.exe"; Description: "Open Get It Taxed"; Flags: nowait postinstall skipifsilent
