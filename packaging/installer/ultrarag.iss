; packaging/installer/ultrarag.iss — Inno Setup 脚本（产物为 StaffDeck）
; 由 build_windows.ps1 调用：ISCC.exe packaging\installer\ultrarag.iss
; VERSION 通过环境变量传入（GetEnv）

#define ShopSyncEdition GetEnv('STAFFDECK_SHOP_SYNC_EDITION') == '1'
#if ShopSyncEdition
#define ProductName "StaffDeck 店铺采集"
#define ProductId "StaffDeckShopSync"
#define TaskbarId "ai.staffdeck.shopsync"
#else
#define ProductName "StaffDeck"
#define ProductId "StaffDeck"
#define TaskbarId "ai.staffdeck.desktop"
#endif

[Setup]
AppId={#ProductId}
AppName={#ProductName}
AppVersion={#GetEnv('VERSION')}
AppVerName={#ProductName} {#GetEnv('VERSION')}
AppPublisher=StaffDeck
#if ShopSyncEdition
DefaultDirName={localappdata}\Programs\StaffDeckShopSync
#else
DefaultDirName={autopf}\StaffDeck
#endif
DefaultGroupName={#ProductName}
OutputDir=..\out
OutputBaseFilename=StaffDeck-setup
SetupIconFile=..\assets\staffdeck.ico
UninstallDisplayIcon={app}\staffdeck.exe
UninstallDisplayName={#ProductName}
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64os
PrivilegesRequired=lowest
WizardStyle=modern
DisableWelcomePage=no
DisableDirPage=no
DisableProgramGroupPage=no
DisableReadyPage=no
VersionInfoVersion={#GetEnv('WINDOWS_VERSION_INFO_VERSION')}
VersionInfoProductName=StaffDeck
VersionInfoProductVersion={#GetEnv('WINDOWS_VERSION_INFO_VERSION')}
VersionInfoCompany=StaffDeck
VersionInfoDescription=StaffDeck Installer
#if GetEnv('WINDOWS_SIGN_ENABLED') == '1'
SignTool=staffdeck
SignedUninstaller=yes
#endif

[InstallDelete]
; Regenerate the bundled Python environment on upgrade. Extensions from a
; previous Python ABI cannot be loaded by the new desktop executable.
Type: filesandordirs; Name: "{app}\_internal"; Check: IsStaffDeckUpgrade

[Files]
; PyInstaller onedir 产物整体安装
Source: "..\out\staffdeck\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Code]
function IsStaffDeckUpgrade: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\staffdeck.exe'));
end;

#if !ShopSyncEdition
[Registry]
Root: HKCU; Subkey: "Software\Classes\staffdeck"; ValueType: string; ValueData: "URL:StaffDeck Protocol"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\staffdeck"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\staffdeck\DefaultIcon"; ValueType: string; ValueData: "{app}\staffdeck.exe,0"
Root: HKCU; Subkey: "Software\Classes\staffdeck\shell\open\command"; ValueType: string; ValueData: """{app}\staffdeck.exe"" ""%1"""
#endif

[Icons]
Name: "{group}\{#ProductName}"; Filename: "{app}\staffdeck.exe"; AppUserModelID: "{#TaskbarId}"
Name: "{autodesktop}\{#ProductName}"; Filename: "{app}\staffdeck.exe"; AppUserModelID: "{#TaskbarId}"

[Run]
Filename: "{app}\staffdeck.exe"; Description: "启动 StaffDeck"; Flags: postinstall nowait skipifsilent
