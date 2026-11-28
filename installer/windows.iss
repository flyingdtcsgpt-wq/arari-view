; MoaView 설치 파일 (Inno Setup 6)
#define AppName "MoaView"
#define AppVersion "1.0.0"

[Setup]
AppId={{6E2B6A0C-7F7E-4B8E-9C11-4D0A6F3E2B91}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=MoaView
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
OutputDir=..\dist
OutputBaseFilename=MoaView-Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\MoaView.exe
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog
WizardStyle=modern

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"; Flags: unchecked
Name: "contextmenu"; Description: "탐색기 우클릭 메뉴에 'MoaView 로 보기' 추가 (이미지·RAW·압축파일·폴더)"

[Files]
Source: "..\LICENSE"; DestDir: "{app}"
Source: "..\THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"
Source: "..\dist\MoaView\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\MoaView.exe"
Name: "{group}\{#AppName} 제거"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\MoaView.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\MoaView.exe"; Parameters: "--register"; Tasks: contextmenu; Flags: runhidden
Filename: "{app}\MoaView.exe"; Description: "MoaView 실행"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\MoaView.exe"; Parameters: "--unregister"; Flags: runhidden; RunOnceId: "unreg"
