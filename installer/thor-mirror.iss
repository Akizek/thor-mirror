; Thor Mirror - Windows installer (Inno Setup 6)
; Built by GitHub Actions: iscc /DAppVersion=X.Y.Z /DSourceDir=package\ThorMirror thor-mirror.iss
; Installs for the current user only (no administrator rights), in
; %LOCALAPPDATA%\Programs\Thor Mirror, with a desktop shortcut and a
; Start menu entry. settings.json and thor_mirror.log stay there, next to
; the program, and are kept when updating.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\package\ThorMirror"
#endif

[Setup]
AppId={{7E4C2B9A-3F1D-4B8E-9C6A-2D5F8A1B0C3E}
AppName=Thor Mirror
AppVersion={#AppVersion}
AppVerName=Thor Mirror {#AppVersion}
AppPublisher=Akizek
AppPublisherURL=https://github.com/Akizek/thor-mirror
AppSupportURL=https://github.com/Akizek/thor-mirror/issues
AppUpdatesURL=https://github.com/Akizek/thor-mirror/releases
DefaultDirName={localappdata}\Programs\Thor Mirror
DefaultGroupName=Thor Mirror
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=..
OutputBaseFilename=ThorMirror-Setup-v{#AppVersion}
SetupIconFile=..\docs\icon.ico
UninstallDisplayIcon={app}\ThorMirror.exe
UninstallDisplayName=Thor Mirror
LicenseFile=..\LICENSE
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
VersionInfoVersion={#AppVersion}
VersionInfoCompany=Akizek
VersionInfoDescription=Thor Mirror installer
VersionInfoProductName=Thor Mirror
VersionInfoCopyright=Copyright (c) 2026 Akizek - MIT License

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Thor Mirror"; Filename: "{app}\ThorMirror.exe"
Name: "{autodesktop}\Thor Mirror"; Filename: "{app}\ThorMirror.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ThorMirror.exe"; Description: "{cm:LaunchProgram,Thor Mirror}"; Flags: nowait postinstall skipifsilent
; Update from inside Thor Mirror (silent setup): open the new version at the end
Filename: "{app}\ThorMirror.exe"; Flags: nowait; Check: WizardSilent

[UninstallRun]
; adb keeps running in the background after mirroring: stop it so the
; folder can be removed
Filename: "{app}\adb.exe"; Parameters: "kill-server"; Flags: runhidden skipifdoesntexist; RunOnceId: "StopAdb"

[UninstallDelete]
Type: files; Name: "{app}\thor_mirror.log"
Type: files; Name: "{app}\thor_mirror.log.old"
Type: files; Name: "{app}\device_ip.txt"

[Code]
// Before copying the files: Thor Mirror's adb keeps running in the background
// after mirroring, and Windows refuses to replace a running adb.exe
// ("DeleteFile failed; code 5"). Stop it first: politely, then for good
// (only the adb.exe of this folder, not another program's adb).
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  Adb: String;
begin
  Adb := ExpandConstant('{app}\adb.exe');
  if FileExists(Adb) then
  begin
    Exec(Adb, 'kill-server', '', SW_HIDE, ewWaitUntilTerminated, Code);
    Exec('powershell.exe',
      '-NoProfile -NonInteractive -Command "Get-Process adb,ThorMirror -ErrorAction SilentlyContinue | ' +
      'Where-Object { $_.Path -like ''' + ExpandConstant('{app}') + '\*'' } | Stop-Process -Force"',
      '', SW_HIDE, ewWaitUntilTerminated, Code);
    Sleep(700);
  end;
  Result := '';
end;
