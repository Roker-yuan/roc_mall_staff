; packaging/installer/ultrarag.iss — Inno Setup 脚本（产物为 ZHERON）
; 由 build_windows.ps1 调用：ISCC.exe packaging\installer\ultrarag.iss
; VERSION 通过环境变量传入（GetEnv）

#define ShopSyncEdition GetEnv('STAFFDECK_SHOP_SYNC_EDITION') == '1'
#if ShopSyncEdition
#define ProductName "知鹭 ZHERON 店铺采集"
; Keep the installed product identity so upgrades preserve data and uninstall correctly.
#define ProductId "StaffDeckShopSync"
#define TaskbarId "ai.staffdeck.shopsync"
#else
#define ProductName "知鹭 ZHERON"
#define ProductId "StaffDeck"
#define TaskbarId "ai.staffdeck.desktop"
#endif

[Setup]
AppId={#ProductId}
AppName={#ProductName}
AppVersion={#GetEnv('VERSION')}
AppVerName={#ProductName} {#GetEnv('VERSION')}
AppPublisher=ZHERON
#if ShopSyncEdition
DefaultDirName={localappdata}\Programs\ZHERONShopSync
#else
DefaultDirName={autopf}\ZHERON
#endif
DefaultGroupName={#ProductName}
OutputDir=..\out
OutputBaseFilename=ZHERON-setup
SetupIconFile=..\assets\zheron.ico
UninstallDisplayIcon={app}\zheron.exe
UninstallDisplayName={#ProductName}
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64os
PrivilegesRequired=lowest
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
DisableWelcomePage=no
DisableDirPage=no
DisableProgramGroupPage=no
DisableReadyPage=no
VersionInfoVersion={#GetEnv('WINDOWS_VERSION_INFO_VERSION')}
VersionInfoProductName=ZHERON
VersionInfoProductVersion={#GetEnv('WINDOWS_VERSION_INFO_VERSION')}
VersionInfoCompany=ZHERON
VersionInfoDescription=ZHERON Installer
#if GetEnv('WINDOWS_SIGN_ENABLED') == '1'
SignTool=zheron
SignedUninstaller=yes
#endif

[InstallDelete]
; Regenerate the bundled Python environment on upgrade. Extensions from a
; previous Python ABI cannot be loaded by the new desktop executable.
Type: filesandordirs; Name: "{app}\_internal"; Check: IsZHERONUpgrade
Type: files; Name: "{app}\staffdeck.exe"
Type: files; Name: "{autodesktop}\StaffDeck.lnk"
Type: files; Name: "{autodesktop}\StaffDeck 店铺采集.lnk"
Type: files; Name: "{autoprograms}\StaffDeck\StaffDeck.lnk"
Type: files; Name: "{autoprograms}\StaffDeck 店铺采集\StaffDeck 店铺采集.lnk"

[Files]
; PyInstaller onedir 产物整体安装
Source: "..\out\zheron\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Code]
function IsZHERONUpgrade: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\zheron.exe')) or FileExists(ExpandConstant('{app}\staffdeck.exe'));
end;

#if !ShopSyncEdition
[Registry]
Root: HKCU; Subkey: "Software\Classes\zheron"; ValueType: string; ValueData: "URL:ZHERON Protocol"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\zheron"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\zheron\DefaultIcon"; ValueType: string; ValueData: "{app}\zheron.exe,0"
Root: HKCU; Subkey: "Software\Classes\zheron\shell\open\command"; ValueType: string; ValueData: """{app}\zheron.exe"" ""%1"""
; Existing deep links continue to open the renamed application.
Root: HKCU; Subkey: "Software\Classes\staffdeck"; ValueType: string; ValueData: "URL:ZHERON Protocol"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\staffdeck"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\staffdeck\shell\open\command"; ValueType: string; ValueData: """{app}\zheron.exe"" ""%1"""
#endif

[Icons]
Name: "{group}\{#ProductName}"; Filename: "{app}\zheron.exe"; AppUserModelID: "{#TaskbarId}"
Name: "{autodesktop}\{#ProductName}"; Filename: "{app}\zheron.exe"; AppUserModelID: "{#TaskbarId}"

[Run]
Filename: "{app}\zheron.exe"; Description: "启动 ZHERON"; Flags: postinstall nowait skipifsilent
