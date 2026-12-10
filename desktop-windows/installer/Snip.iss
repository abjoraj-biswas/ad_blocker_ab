; Inno Setup script for Snip (Windows).
;
; Build the app first (build.bat), then:
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\Snip.iss
; Output: installer\Output\Snip-Setup-v<version>.exe
;
; Upgrading from MyAdBlocker (Snip's name before v1.1.0):
;   * AppId is the SAME as MyAdBlocker's, so Windows sees one app: installing
;     Snip upgrades the old install (one entry in Installed apps) instead of
;     putting a second app next to it.
;   * A running MyAdBlocker is closed first, then its program folder
;     (C:\Program Files\MyAdBlocker) and its Start Menu / desktop shortcuts are
;     removed. Its settings, statistics and hosts backup are NOT touched: Snip
;     copies them over the first time it starts, and replaces the old
;     "MyAdBlocker" start-up task with "Snip" if start with Windows was on.
;
; Updating (Snip runs this installer with /VERYSILENT, see platform_windows.py):
; the same AppId makes it an upgrade in place, and Snip is opened again at the
; end. Nothing here may touch %APPDATA%\Snip (settings, statistics) or
; %LOCALAPPDATA%\Snip (logs, the Chrome extension's permanent folder);
; desktop-windows/tests/test_update_windows.py checks that.
;
; Uninstalling removes Snip's section from the hosts file (so it's back to
; the original, plus anything you added yourself since), deletes the "Snip"
; start-up task, and flushes the DNS cache. If the DNS filter was in use, it
; puts the network adapters' DNS settings back and removes the "Snip DNS" task.
;
; It does NOT delete your statistics (%APPDATA%\Snip\stats.db and
; stats.backup.db): reinstalling continues the same lifetime totals. Delete
; that folder yourself to remove them (see the README).

#define AppName "Snip"
#define AppVersion "1.5.0"
#define AppURL "https://github.com/abjoraj-biswas/snip"
#define AppExe "Snip.exe"
#define HostExe "SnipHost.exe"
#define OldName "MyAdBlocker"

[Setup]
; Never change AppId: it's what makes this an upgrade of MyAdBlocker 1.0.
AppId={{6B3E1C52-7D0A-4C8E-9A51-2F4B8D7E1A90}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases/latest
AppComments=Snip: cut out ads and trackers.
VersionInfoVersion={#AppVersion}
VersionInfoDescription=Snip: cut out ads and trackers.
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
; The old install lived in ...\MyAdBlocker; install Snip in ...\Snip instead.
UsePreviousAppDir=no
UsePreviousGroup=no
DisableProgramGroupPage=yes
; The app changes a system file, so install for all users with admin rights.
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename=Snip-Setup-v{#AppVersion}
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; MyAdBlocker 1.0's program folder and shortcuts (it's closed first, see [Code]).
; Its data in %APPDATA%\MyAdBlocker is left alone.
Type: filesandordirs; Name: "{autopf}\{#OldName}"
Type: filesandordirs; Name: "{autoprograms}\{#OldName}"
Type: files; Name: "{autoprograms}\{#OldName}.lnk"
Type: files; Name: "{autodesktop}\{#OldName}.lnk"

[Files]
Source: "..\dist\Snip\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "Snip: cut out ads and trackers."
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
; The DNS filter is closed with the app (see [Code]): start it again at once,
; because Windows uses it to look up every name. Does nothing if it isn't set up.
Filename: "{sys}\schtasks.exe"; Parameters: "/Run /TN ""{#AppName} DNS"""; Flags: runhidden
; After a silent update there is no last page with "Launch Snip".
Filename: "{app}\{#AppExe}"; Flags: nowait skipifnotsilent shellexec
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent shellexec

[UninstallRun]
; 1) Close the running app (and its tray icon).
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#AppExe}"; Flags: runhidden; RunOnceId: "KillApp"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#HostExe}"; Flags: runhidden; RunOnceId: "KillHost"
; 2) Undo our changes: remove the hosts section (an old MyAdBlocker section
;    too; falls back to the original backup if the markers were damaged),
;    restore the adapters' DNS settings if the DNS filter was on, delete the
;    start-up task, flush DNS.
Filename: "{app}\{#AppExe}"; Parameters: "--uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "Cleanup"
; 3) Belt and braces: make sure the scheduled tasks are gone, including
;    MyAdBlocker's in case Snip was never opened after the upgrade.
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""{#AppName}"" /F"; Flags: runhidden; RunOnceId: "DelTask"
Filename: "{sys}\schtasks.exe"; Parameters: "/End /TN ""{#AppName} DNS"""; Flags: runhidden; RunOnceId: "EndDnsTask"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""{#AppName} DNS"" /F"; Flags: runhidden; RunOnceId: "DelDnsTask"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""{#OldName}"" /F"; Flags: runhidden; RunOnceId: "DelOldTask"

[UninstallDelete]
; Only the program folder. %APPDATA%\Snip (settings, stats.db with the
; lifetime statistics, stats.backup.db) and the hosts backup are kept on
; purpose, so a reinstall continues where you left off. Never add
; {userappdata}\Snip here.
Type: filesandordirs; Name: "{app}"

[Code]
procedure CloseProgram(const ExeName: String);
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM "' + ExeName + '"', '',
       SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  { An old MyAdBlocker (or an older Snip) still running would keep its files
    locked. Settings are saved as soon as they change, so nothing is lost. }
  CloseProgram('{#OldName}.exe');
  CloseProgram('{#OldName}Host.exe');
  CloseProgram('{#AppExe}');
  CloseProgram('{#HostExe}');
  Result := '';
end;
