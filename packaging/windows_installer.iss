; Inno Setup script - Windows installer for RRS Part List Studio
; Build after PyInstaller:  iscc /DAppVersion=0.1.0 packaging\windows_installer.iss
; Output: dist\installer\RRS-PartListStudio-Setup.exe (the name stays the same: a link to the latest release always works)
; The program updates itself with:  Setup.exe /VERYSILENT /WAITPID=<its process> /TARGET=<the .exe> /REOPEN=1  (core/updater.py)

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#define AppName "RRS Part List Studio"
#define AppExe "RRS Part List Studio.exe"

[Setup]
AppId={{6C1E2A53-7B0B-4E8E-9C4D-2F5B9A6E1A01}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=RRS
DefaultDirName={autopf}\RRS Part List Studio
DefaultGroupName=RRS Part List Studio
DisableProgramGroupPage=yes
OutputDir=..\dist\installer
OutputBaseFilename=RRS-PartListStudio-Setup
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Installing for the current user only needs no administrator rights.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\RRS Part List Studio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; Double-click a .rrspl job file to open it in the program.
Root: HKA; Subkey: "Software\Classes\.rrspl"; ValueType: string; ValueName: ""; ValueData: "RRS.PartList"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\RRS.PartList"; ValueType: string; ValueName: ""; ValueData: "RRS Part List"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\RRS.PartList\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExe},0"
Root: HKA; Subkey: "Software\Classes\RRS.PartList\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""

[Run]
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: Reopen
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
function OpenProcess(Access: DWORD; Inherit: BOOL; Pid: DWORD): THandle; external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(Handle: THandle; Milliseconds: DWORD): DWORD; external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): BOOL; external 'CloseHandle@kernel32.dll stdcall';

const
  RunOnce = 'Software\Microsoft\Windows\CurrentVersion\RunOnce';
  RepairName = 'RRS Part List Studio Update';

function Param(Name: String): String;
begin
  Result := ExpandConstant('{param:' + Name + '|}');
end;

{ The file of a running program cannot be opened for writing. }
function IsFree(FileName: String): Boolean;
var
  Stream: TFileStream;
begin
  Result := not FileExists(FileName);
  if not Result then
  try
    Stream := TFileStream.Create(FileName, fmOpenReadWrite);
    Stream.Free;
    Result := True;
  except
  end;
end;

{ Started by the program itself: wait until it has ended (it may still be finishing a job after its window is gone), and
  until no other window of it is open. Nothing is installed under somebody who works in it: then at the next closing. }
function InitializeSetup(): Boolean;
var
  Pid, Tries, Code: Integer;
  Handle: THandle;
begin
  Result := True;
  Pid := StrToIntDef(Param('WAITPID'), 0);
  if Pid > 0 then
  begin
    Handle := OpenProcess($00100000, False, Pid);
    if Handle <> 0 then
    begin
      Result := WaitForSingleObject(Handle, 300000) = 0;
      CloseHandle(Handle);
    end;
  end;
  if Param('TARGET') <> '' then
  begin
    Tries := 0;
    while Result and not IsFree(Param('TARGET')) do
    begin
      Sleep(500);
      Tries := Tries + 1;
      Result := Tries < 600;
    end;
    if not Result and (Param('REOPEN') = '1') then
      Exec(Param('TARGET'), '', '', SW_SHOWNORMAL, ewNoWait, Code);
  end;
end;

{ While the files are replaced: if the power goes off now, Windows runs this Setup again at the next sign-in. }
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if Param('WAITPID') = '' then
    exit;
  if CurStep = ssInstall then
    RegWriteStringValue(HKCU, RunOnce, RepairName,
      '"' + ExpandConstant('{srcexe}') + '" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /NOCLOSEAPPLICATIONS');
  if CurStep = ssPostInstall then
    RegDeleteValue(HKCU, RunOnce, RepairName);
end;

procedure DeinitializeSetup();
begin
  if Param('WAITPID') <> '' then
    RegDeleteValue(HKCU, RunOnce, RepairName);
end;

function Reopen(): Boolean;
begin
  Result := Param('REOPEN') = '1';
end;
