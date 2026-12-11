; Inno Setup script for unsigned STOMS Windows installer.
; Invoked by CI with:
;   iscc /DAppVersion=1.0.1 /DVariantSuffix="" /DSourceDir=dist\stoms packaging\desktop\stoms.iss

#ifndef AppVersion
  #define AppVersion "1.0.1"
#endif
#ifndef VariantSuffix
  #define VariantSuffix ""
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\stoms"
#endif

[Setup]
AppId={{8D7B2378-3A2C-4E1A-96A7-6E21B7E0D4A1}
AppName=STOMS
AppVersion={#AppVersion}
AppPublisher=STOMS Contributors
DefaultDirName={localappdata}\Programs\STOMS
DefaultGroupName=STOMS
PrivilegesRequired=lowest
OutputDir=..\..\release-artifacts
OutputBaseFilename=stoms{#VariantSuffix}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\STOMS"; Filename: "{app}\stoms.exe"
Name: "{autodesktop}\STOMS"; Filename: "{app}\stoms.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\stoms.exe"; Description: "Launch STOMS"; Flags: nowait postinstall skipifsilent
