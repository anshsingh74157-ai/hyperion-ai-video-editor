; Future HYPERION Windows Installer Template (Inno Setup 6 — UI Upgrade 3)
; NOTE: Frozen v1.0.0-rc1 artifacts remain untouched under packaging\installer.iss
;       and release\*. This template is for future HYPERION builds only.
;       Preserves AppId and %LOCALAPPDATA%\AI Video Editor\ so existing user
;       projects, settings, autosaves, logs, and FFmpeg paths survive upgrades.

#define MyAppName "HYPERION"
#define MyAppTagline "AI Video Editor"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "AI Video Editor"
#define MyAppExeName "HYPERION.exe"
#define MyPortableDir "..\release\portable\HYPERION"

[Setup]
AppId={{A7E4B6C2-58B3-4F29-9A7B-14C92E8D110F}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
DisableDirPage=no
DisableProgramGroupPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release\installer
OutputBaseFilename=HYPERION Setup
SetupIconFile=..\packaging\app_icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} — {#MyAppTagline}
InfoBeforeFile=..\packaging\NOTICE.txt
Compression=lzma2/normal
SolidCompression=yes
LZMANumBlockThreads=4
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
VersionInfoVersion=1.0.0.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} — {#MyAppTagline} Windows Installer
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#MyPortableDir}\*"; DestDir: "{app}"; Excludes: "*.env,.env*,*.log,.venv\*,.build_venv\*,tests\*,input\*,output\*,previews\*,ffmpeg.exe,ffprobe.exe"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
