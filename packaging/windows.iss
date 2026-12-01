#ifndef AppVersion
  #error Pass /DAppVersion using the value from yaab/version.py.
#endif
#define ProjectProgId "YAAB.Project"

[Setup]
AppId={{5D572A93-A401-4DDF-9D75-B6B63E44E557}
AppName=Yet Another Audiobook Builder
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\YAAB
DefaultGroupName=Yet Another Audiobook Builder
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=YAAB-windows-x64-setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\YAAB.exe
ChangesAssociations=yes

[Files]
Source: "..\dist\YAAB\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Yet Another Audiobook Builder"; Filename: "{app}\YAAB.exe"

[Registry]
Root: HKA; Subkey: "Software\Classes\{#ProjectProgId}"; ValueType: string; ValueData: "YAAB Audiobook Project"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\{#ProjectProgId}\DefaultIcon"; ValueType: string; ValueData: """{app}\YAAB.exe"",0"
Root: HKA; Subkey: "Software\Classes\{#ProjectProgId}\shell\open\command"; ValueType: string; ValueData: """{app}\YAAB.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\.yaab\OpenWithProgids"; ValueType: string; ValueName: "{#ProjectProgId}"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\YAAB.exe\SupportedTypes"; ValueType: string; ValueName: ".yaab"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.yaab"; ValueType: string; ValueData: "{#ProjectProgId}"; Flags: createvalueifdoesntexist; Check: NoProjectHandler

[Code]
function NoProjectHandler: Boolean;
begin
  { Check the merged registry so existing per-machine associations are respected. }
  Result := not RegValueExists(HKCR, '.yaab', '');
end;
