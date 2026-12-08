; ArariView 설치 파일 (Inno Setup 6)
#define AppName "ArariView"
#define AppVersion "1.0.0"

[Setup]
AppId={{3A7C1E55-2B9D-4F61-A8E2-7C4D90B1F6A3}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=ArariView
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
OutputDir=..\dist
OutputBaseFilename=ArariView-Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\ArariView.exe
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"; Flags: unchecked
Name: "contextmenu"; Description: "탐색기 우클릭 메뉴에 'ArariView 로 보기' 추가 (이미지·RAW·압축파일·폴더)"

[Files]
Source: "..\LICENSE"; DestDir: "{app}"
Source: "..\THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"
Source: "..\dist\ArariView\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\ArariView.exe"
Name: "{group}\{#AppName} 제거"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\ArariView.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ArariView.exe"; Parameters: "--register"; Tasks: contextmenu; Flags: runhidden
Filename: "{app}\ArariView.exe"; Description: "ArariView 실행"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\ArariView.exe"; Parameters: "--unregister"; Flags: runhidden; RunOnceId: "unreg"
