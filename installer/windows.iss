; Windows installer for YouTube OBS Server (Inno Setup 6).
; Build it with build_windows.ps1 in the project folder, which runs PyInstaller first.

#define AppName "YouTube OBS Server"
#define AppVersion "2.1.10"
#define AppPublisher "Brahma Kumaris"
#define AppExe "YouTubeOBSServer.exe"
#define AppKey "YouTubeOBSServer"
#define AppUserModelID "BrahmaKumaris.YouTubeOBSServer"

[Setup]
; Same AppId as version 1, so this installs over it as an upgrade.
AppId={{B3996E07-7603-41C0-996C-D3F50B4E0280}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=YouTubeOBSServer-Setup-{#AppVersion}
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; "Install for all users" (needs admin, allows the firewall option) or "Install just for me" (no admin).
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
; Ask to close the app if it is running during install, upgrade or uninstall.
AppMutex=YouTubeOBSServerMutex
CloseApplications=yes
RestartApplications=no
UsedUserAreasWarning=no
WizardStyle=modern
Compression=lzma2
SolidCompression=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "&Launch automatically when I sign in to Windows (auto run)"; GroupDescription: "Auto run:"
Name: "firewall"; Description: "Allow &phones and other computers on my network to connect (adds a Windows Firewall rule for private networks)"; GroupDescription: "Network:"; Check: IsAdminInstallMode

[InstallDelete]
; Clear files from an older build before copying the new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\YouTubeOBSServer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; AppUserModelID: "{#AppUserModelID}"

[Registry]
; Auto run at sign-in. The app's own "Launch when I sign in" switch uses the same entry.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#AppKey}"; ValueData: """{app}\{#AppExe}"" --startup"; Tasks: startup; Flags: uninsdeletevalue

[Run]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName}"""; Flags: runhidden; Tasks: firewall
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""{#AppName}"" dir=in action=allow program=""{app}\{#AppExe}"" enable=yes profile=private,domain"; Flags: runhidden; Tasks: firewall; StatusMsg: "Allowing network access..."
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName} now"; Flags: nowait postinstall skipifsilent
; After an update started from inside the app (it passes /RESTARTAPP), start the app again.
Filename: "{app}\{#AppExe}"; Parameters: "--startup"; Flags: nowait runasoriginaluser; Check: ShouldRestartApp

[UninstallRun]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""{#AppName}"""; Flags: runhidden; RunOnceId: "RemoveFirewallRule"

[Code]
function ShouldRestartApp: Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/RESTARTAPP') = 0 then
      Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    { Remove auto run even if it was turned on from inside the app. }
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#AppKey}');
  end;
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{userappdata}\{#AppKey}');
    if DirExists(DataDir) and (not UninstallSilent) then
      if MsgBox('Also delete your saved routes, PIN and settings?' + #13#10#13#10 +
                'Choose No to keep them for the next time you install {#AppName}.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
