; Revoice Lite standalone Windows desktop installer (per-user, no admin).
#define AppName "Revoice Lite"
#define AppVersion "0.3.0"
#define AppPublisher "Revoice Lite"
#define AppExe "RevoiceLite.exe"
#define BuildRoot "..\..\.runtime\desktop-stage\RevoiceLite-win32-x64"
#ifdef SMOKE_TEST
#define BuildOutputDir "..\..\.tmp\installer-smoke-dist"
#define BuildOutputBase "Revoice-Lite-smoke"
#else
#define BuildOutputDir "..\..\dist\payload"
#define BuildOutputBase "Revoice-Lite-Setup-0.3.0-x64"
#endif

[Setup]
AppId={{B4F0B8C9-2F3A-4BE7-AF7E-65E8C6B1B2A1}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion=0.3.0.0
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} standalone desktop installer
VersionInfoProductName={#AppName}
VersionInfoProductVersion=0.3.0
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
OutputDir={#BuildOutputDir}
OutputBaseFilename={#BuildOutputBase}
SetupIconFile=..\src\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName} {#AppVersion}
; Fast LZMA2 keeps first-install builds practical; model weights are already near-incompressible.
#ifdef SMOKE_TEST
Compression=zip/1
#else
Compression=lzma2/fast
#endif
SolidCompression=yes
; Inno Setup caps a single Setup.exe payload at 4.2 GB. Split the approved offline
; bundle into 2 GB slices; the tiny Setup.exe must stay beside its slice files.
DiskSpanning=yes
DiskSliceSize=2000000000
CloseApplications=yes
CloseApplicationsFilter={#AppExe}
RestartApplications=no
SetupLogging=yes
UsePreviousAppDir=yes
UsePreviousTasks=yes
WizardStyle=modern
WizardSizePercent=110
ShowLanguageDialog=no
DisableStartupPrompt=yes
#ifdef SMOKE_TEST
; The CI sandbox cannot write Start Menu shortcuts or HKCU; verify payload extraction and launch.
Uninstallable=no
CreateUninstallRegKey=no
#endif

[Files]
Source: "{#BuildRoot}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: checkedonce

#ifndef SMOKE_TEST
[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--no-sandbox"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppExe}"; AppUserModelID: "com.revoicelite.desktop"; Comment: "Revoice Lite 本地视频配音工作台"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--no-sandbox"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppExe}"; AppUserModelID: "com.revoicelite.desktop"; Comment: "Revoice Lite 本地视频配音工作台"; Tasks: desktopicon
#endif

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "--no-sandbox"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent
