#ifndef MyAppVersion
  #define MyAppVersion "1.2.0"
#endif

[Setup]
AppId={{8E9D2B31-5F4A-4C61-B9A8-2D7E4F10A3C9}
AppName=视频下载器
AppVersion={#MyAppVersion}
AppVerName=视频下载器 v{#MyAppVersion}
AppPublisher=LocalVideoTools
DefaultDirName={autopf}\VideoDownloader
DefaultGroupName=视频下载器
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=release
OutputBaseFilename=VideoDownloader-v{#MyAppVersion}-win-x64-Setup
SetupIconFile=assets\app-icon.ico
UninstallDisplayIcon={app}\VideoDownloader.exe
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=LICENSE

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "在桌面创建快捷方式"; GroupDescription: "快捷方式选项:"; Flags: checkedonce

[Files]
Source: "dist\VideoDownloader\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\视频下载器"; Filename: "{app}\VideoDownloader.exe"
Name: "{autodesktop}\视频下载器"; Filename: "{app}\VideoDownloader.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VideoDownloader.exe"; Description: "立即启动视频下载器"; Flags: nowait postinstall skipifsilent
