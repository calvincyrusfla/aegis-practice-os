; Inno Setup 6 script. All names come from /D defines passed by build.ps1.
#ifndef AppName
  #error AppName not defined; build with installer\build.ps1
#endif

[Setup]
AppId={{{#AppId}}
AppName={#AppName}
AppVerName={#AppName} {#AppVersion}
AppVersion={#AppVersion}
AppPublisher={#Publisher}
DefaultDirName={localappdata}\Programs\{#ShortName}
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename={#ShortName}-Setup-{#AppVersion}
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#ShortName}.exe
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked

[Files]
Source: "{#AppDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#PgDir}\*"; DestDir: "{app}\pgsql"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#ShortName}.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#ShortName}.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\{#ShortName}.exe"; Description: "Start {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
var
  DeleteData: Boolean;

function InitializeUninstall(): Boolean;
begin
  if UninstallSilent then
    { Silent uninstall keeps data unless /DELETEDATA=1 is passed. }
    DeleteData := ExpandConstant('{param:DELETEDATA|0}') = '1'
  else
    DeleteData := MsgBox('Also delete my data (database, logs and settings in %LOCALAPPDATA%\{#ShortName})?' + #13#10 +
      'Choose No to keep your data.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DeleteData then
    DelTree(ExpandConstant('{localappdata}\{#ShortName}'), True, True, True);
end;
