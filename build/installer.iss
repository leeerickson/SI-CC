; Inno Setup script for SI Caption Studio. Compiled by build\release.ps1:
;   ISCC /DAppVersion=1.1.0 /DSourceDir=<onedir build> /DOutDir=<folder> /DIconFile=<app.ico> installer.iss
; Installs per user (no administrator prompt) so the app can update itself.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6E0B6C0B-5B0E-4E7C-9B56-51CA97105D10}
AppName=SI Caption Studio
AppVersion={#AppVersion}
AppVerName=SI Caption Studio {#AppVersion}
AppPublisher=StreamingIdiot
AppPublisherURL=https://streamingidiot.com
AppSupportURL=https://github.com/leeerickson/SI-Caption-Studio
AppUpdatesURL=https://github.com/leeerickson/SI-Caption-Studio/releases
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\SI Caption Studio
DefaultGroupName=SI Caption Studio
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutDir}
OutputBaseFilename=SI-Caption-Studio-{#AppVersion}-Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\SI Caption Studio.exe
UninstallDisplayName=SI Caption Studio
LicenseFile={#SourceRoot}\LICENSE
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[InstallDelete]
; files of an older version that the new one no longer has
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#SourceRoot}\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "{#SourceRoot}\THIRD-PARTY.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\SI Caption Studio"; Filename: "{app}\SI Caption Studio.exe"
Name: "{autodesktop}\SI Caption Studio"; Filename: "{app}\SI Caption Studio.exe"; Tasks: desktopicon

[Run]
; normal install: offer to start it. Silent install (the in-app updater): start it again.
Filename: "{app}\SI Caption Studio.exe"; Description: "Start SI Caption Studio"; Flags: nowait postinstall skipifsilent
Filename: "{app}\SI Caption Studio.exe"; Flags: nowait; Check: WizardSilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
