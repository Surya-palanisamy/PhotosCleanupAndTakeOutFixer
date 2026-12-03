#define MyAppVersion "3.13"
[Setup]
AppId=TakeoutManager.Motion
AppName=Takeout Manager
AppVersion={#MyAppVersion}
DefaultDirName={localappdata}\Programs\TakeoutManager
DefaultGroupName=Takeout Manager
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=TakeoutManager_Setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\TakeoutManager.exe
[Files]
Source: "dist\TakeoutManager\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
[Icons]
Name: "{group}\Takeout Manager"; Filename: "{app}\TakeoutManager.exe"
Name: "{autodesktop}\Takeout Manager"; Filename: "{app}\TakeoutManager.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\TakeoutManager.exe"; Description: "Launch Takeout Manager"; Flags: nowait postinstall skipifsilent
