#define WolfVersion "3.0"
#ifndef WolfBinary
#define WolfBinary "dist\WolfTelemetry.exe"
#endif
[Setup]
AppId=WolfTelemetry
AppName=Wolf Telemetry
AppVersion={#WolfVersion}
VersionInfoVersion={#WolfVersion}.0.0
AppPublisher=Wolf Telemetry
AppSupportURL=https://github.com/laionel00/WolfTelemetry/issues
DefaultDirName={localappdata}\Programs\Wolf Telemetry
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
DisableProgramGroupPage=yes
DisableDirPage=yes
SetupIconFile=assets\wolf_telemetry.ico
UninstallDisplayIcon={app}\WolfTelemetry.exe
OutputDir=dist
OutputBaseFilename=WolfTelemetry-Setup-{#WolfVersion}
WizardStyle=modern
Compression=none
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na área de trabalho"; Flags: unchecked

[Files]
Source: "{#WolfBinary}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\Wolf Telemetry"; Filename: "{app}\WolfTelemetry.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\Wolf Telemetry"; Filename: "{app}\WolfTelemetry.exe"; WorkingDir: "{app}"; Tasks: desktopicon
