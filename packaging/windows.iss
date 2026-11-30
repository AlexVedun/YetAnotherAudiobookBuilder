#ifndef AppVersion
  #error Pass /DAppVersion using the value from yaab/version.py.
#endif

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

[Files]
Source: "..\dist\YAAB\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Yet Another Audiobook Builder"; Filename: "{app}\YAAB.exe"
