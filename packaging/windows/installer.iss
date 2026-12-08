[Setup]
AppId=io.github.saulgajda.GnomeTree
AppName=GnomeTree
AppVersion=0.1.0
DefaultDirName={localappdata}\Programs\GnomeTree
DefaultGroupName=GnomeTree
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist
OutputBaseFilename=GnomeTree-Setup-x86_64
SetupIconFile=..\..\dist\GnomeTree\GnomeTree.ico
UninstallDisplayIcon={app}\GnomeTree.ico
Compression=lzma2
SolidCompression=yes
CloseApplications=yes

[Files]
Source: "..\..\dist\GnomeTree\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\GnomeTree"; Filename: "{app}\bin\pythonw.exe"; Parameters: "-I ""{app}\launcher.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\GnomeTree.ico"
Name: "{group}\GnomeTree (demo)"; Filename: "{app}\bin\pythonw.exe"; Parameters: "-I ""{app}\launcher.pyw"" --demo"; WorkingDir: "{app}"; IconFilename: "{app}\GnomeTree.ico"

[Run]
Filename: "{app}\bin\pythonw.exe"; Parameters: "-I ""{app}\launcher.pyw"""; Description: "Uruchom GnomeTree"; Flags: nowait postinstall skipifsilent
