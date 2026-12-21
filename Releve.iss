[Setup]
AppId=Releve.janjawish
AppName=Relevé
AppVersion={#Version}
VersionInfoVersion={#Version}.0
VersionInfoProductName=Releve
VersionInfoProductVersion={#Version}.0
DefaultDirName={localappdata}\Programs\Releve
DefaultGroupName=Relevé
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=no
RestartApplications=no
UninstallDisplayIcon={app}\Releve.exe
OutputBaseFilename=Releve-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Files]
Source: "{#Bundle}\Releve-Portable.exe"; DestDir: "{app}"; DestName: "Releve.exe"; Flags: ignoreversion
Source: "{#Bundle}\Licences\*"; DestDir: "{app}\Licences"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Relevé"; Filename: "{app}\Releve.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\Releve.exe"; Description: "Ouvrir Relevé"; Flags: nowait postinstall skipifsilent
Filename: "{app}\Releve.exe"; Flags: nowait skipifnotsilent; Check: RestartReleve

[Code]
function OpenProcess(Access: Cardinal; Inherit: Boolean; Pid: Cardinal): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(Process: THandle; Timeout: Cardinal): Cardinal;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Pid: Integer;
  Handle: THandle;
begin
  Result := '';
  Pid := StrToIntDef(ExpandConstant('{param:attendre|0}'), 0);
  if Pid > 0 then begin
    Handle := OpenProcess($00100000, False, Pid);
    if Handle <> 0 then begin
      if WaitForSingleObject(Handle, 20000) <> 0 then
        Result := 'Ferme Relevé, puis relance la mise à jour.';
      CloseHandle(Handle);
    end;
  end;
  if CheckForMutexes('Releve-installation-active') then
    Result := 'Ferme toutes les fenêtres de Relevé avant la mise à jour.';
end;

function RestartReleve: Boolean;
begin
  Result := ExpandConstant('{param:relancer|0}') = '1';
end;
