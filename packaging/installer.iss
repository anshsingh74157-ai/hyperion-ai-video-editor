; Phase 14C — Professional Windows Installer Script (Inno Setup 6)
; Compiles the verified Phase 14B portable application into:
;   release\installer\AI Video Editor Setup.exe
; Note: Intentionally excludes .venv, .build_venv, .env/secrets, dev outputs,
; raw footage, and unapproved GPLv3 FFmpeg binaries. Never touches
; %LOCALAPPDATA%\AI Video Editor\ during upgrades or uninstallation.

#define MyAppName "AI Video Editor"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "AI Video Editor"
#define MyAppExeName "AI Video Editor.exe"
#define MyPortableDir "..\release\portable\AI Video Editor"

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
OutputBaseFilename=AI Video Editor Setup
SetupIconFile=..\packaging\app_icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
InfoBeforeFile=..\packaging\NOTICE.txt
Compression=lzma2/normal
SolidCompression=yes
LZMANumBlockThreads=4
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
VersionInfoVersion=1.0.0.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} Windows Installer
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

[Code]
var
  VCRedistWarningShown: Boolean;

function HasSystemVCRedistX64(): Boolean;
var
  Installed: Cardinal;
  MajorVer: Cardinal;
begin
  Result := False;
  if RegQueryDWordValue(HKLM, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed) then
  begin
    if (Installed = 1) and RegQueryDWordValue(HKLM, 'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Major', MajorVer) then
    begin
      if MajorVer >= 14 then
        Result := True;
    end;
  end;
  if (not Result) and RegQueryDWordValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed) then
  begin
    if Installed = 1 then
      Result := True;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpWelcome) and (not VCRedistWarningShown) and (not WizardSilent()) then
  begin
    VCRedistWarningShown := True;
    if not HasSystemVCRedistX64() then
    begin
      SuppressibleMsgBox(
        'Microsoft Visual C++ 2015-2022 Redistributable (x64) was not detected in the Windows registry.' + #13#10 + #13#10 +
        'AI Video Editor bundles core C++ runtime DLLs next to the executable, ' +
        'but if Windows reports missing runtime components on this machine, download and install the official x64 Redistributable from Microsoft:' + #13#10 +
        'https://aka.ms/vs/17/release/vc_redist.x64.exe',
        mbInformation, MB_OK, IDOK
      );
    end;
  end;
end;
