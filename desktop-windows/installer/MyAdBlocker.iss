; Inno Setup script for MyAdBlocker (Windows).
;
; Build the app first (build.bat), then:
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\MyAdBlocker.iss
; Output: installer\Output\MyAdBlocker-Setup.exe
;
; Uninstalling removes MyAdBlocker's section from the hosts file (so it's back
; to the original, plus anything you added yourself since), deletes the
; "MyAdBlocker" start-up task, and flushes the DNS cache.

#define AppName "MyAdBlocker"
#define AppVersion "1.0.0"
#define AppExe "MyAdBlocker.exe"

[Setup]
AppId={{6B3E1C52-7D0A-4C8E-9A51-2F4B8D7E1A90}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppName}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; The app changes a system file, so install for all users with admin rights.
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename=MyAdBlocker-Setup
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\MyAdBlocker\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent shellexec

[UninstallRun]
; 1) Close the running app (and its tray icon).
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#AppExe}"; Flags: runhidden; RunOnceId: "KillApp"
; 2) Undo our changes: remove the hosts section (falls back to the original
;    backup if our markers were damaged), delete the start-up task, flush DNS.
Filename: "{app}\{#AppExe}"; Parameters: "--uninstall"; Flags: runhidden waituntilterminated; RunOnceId: "Cleanup"
; 3) Belt and braces: make sure the scheduled task is gone.
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""MyAdBlocker"" /F"; Flags: runhidden; RunOnceId: "DelTask"

[UninstallDelete]
; Keep %APPDATA%\MyAdBlocker (settings) and the hosts backup, in case you reinstall.
Type: filesandordirs; Name: "{app}"
