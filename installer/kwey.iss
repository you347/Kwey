; Kwey 安装包脚本（Inno Setup 6+）
;
; 构建方式：
;   python build.py --installer
; 或手工：
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DMyAppVersion=0.5.6 installer\kwey.iss
;
; 设计取舍：
; - PrivilegesRequired=lowest：默认装到 %LOCALAPPDATA%\Programs\Kwey，不弹 UAC；
;   安装向导始终显示“选择安装位置”页，可改到任意当前用户可写目录；
; - 已安装标记：安装时把 InstallDir / Version / InstalledAt 写入 HKCU\Software\Kwey；
;   安装器启动时读取该标记（并兼容 Inno 自动生成的 Uninstall 项），已安装时提示
;   “重新安装/升级”而不是重复部署；UsePreviousAppDir 会沿用上次自定义的位置；
; - 卸载不删 %LOCALAPPDATA%\Kwey（日志、模型缓存）——笔记在 vault 里更不该动；
; - CloseApplications=yes：升级时自动关掉旧实例，避免"装完还是旧代码"。

#ifndef MyAppVersion
  #define MyAppVersion "0.5.6"
#endif
#define MyAppName "Kwey"
#define MyAppPublisher "Kwey"
#define MyAppURL "https://gitee.com/ye-jun-hao55/kwey"
#define MyAppExeName "Kwey.exe"

[Setup]
AppId={{7E2C1B54-9A3D-4F6B-8C21-9B4E5D0A71F3}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={localappdata}\Programs\{#MyAppName}
DisableDirPage=no
UsePreviousAppDir=yes
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=..\release
OutputBaseFilename=Kwey-{#MyAppVersion}-win64-setup
SetupIconFile=..\static\icons\kwey.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes

[Languages]
; 简体中文语言包随仓库分发（installer/ChineseSimplified.isl，v6.5.0+）。
; 缺失时自动退化为纯英文，不让"少一个翻译文件"卡住打包。
#if FileExists(AddBackslash(SourcePath) + "ChineseSimplified.isl")
Name: "chinesesimplified"; MessagesFile: "{#SourcePath}ChineseSimplified.isl"
#endif
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce
Name: "quicklaunchicon"; Description: "{cm:CreateQuickLaunchIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\release\Kwey\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Registry]
; 已安装标记（HKCU 与 PrivilegesRequired=lowest 的 per-user 安装一致）。
; 安装向导在 InitializeSetup 中读取这些值判断是否已安装；卸载时删除整个键。
Root: HKCU; Subkey: "Software\Kwey"; ValueType: string; ValueName: "InstallDir"; ValueData: "{app}"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Kwey"; ValueType: string; ValueName: "Version"; ValueData: "{#MyAppVersion}"
Root: HKCU; Subkey: "Software\Kwey"; ValueType: string; ValueName: "InstalledAt"; ValueData: "{code:GetInstalledAt}"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{userappdata}\Microsoft\Internet Explorer\Quick Launch\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: quicklaunchicon

[Run]
; 升级覆盖同一路径的 exe 后，Windows 可能继续显示缓存的旧图标；
; 安装结束刷新一次图标缓存（静默、不等待，不阻塞完成页）。
Filename: "{sys}\ie4uinit.exe"; Parameters: "-show"; Flags: runhidden nowait; StatusMsg: "刷新图标缓存…"
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 只清程序目录；%LOCALAPPDATA%\Kwey 里的日志/模型缓存保留（重装可复用）
Type: filesandordirs; Name: "{app}"

[Code]
var
  DetectedVersion: String;
  DetectedDir: String;

function GetInstalledAt(Param: String): String;
begin
  Result := GetDateTimeString('yyyy-mm-dd hh:nn:ss', '-', ':');
end;

// 读取已安装标记：优先 HKCU\Software\Kwey（本脚本写入的显式标记），
// 回落到 Inno 自动维护的 Uninstall 项（兼容旧版本安装包安装的用户）。
function DetectPreviousInstall(out Ver, Dir: String): Boolean;
var
  UninstallKey: String;
begin
  if RegQueryStringValue(HKCU, 'Software\Kwey', 'Version', Ver)
     and RegQueryStringValue(HKCU, 'Software\Kwey', 'InstallDir', Dir) then
  begin
    Result := True;
    Exit;
  end;
  UninstallKey := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1';
  Result := RegQueryStringValue(HKCU, UninstallKey, 'DisplayVersion', Ver)
            and RegQueryStringValue(HKCU, UninstallKey, 'InstallLocation', Dir);
end;

// 已安装则提示“重新安装/升级”，避免重复部署；点“否”直接退出安装。
function InitializeSetup(): Boolean;
var
  Ver, Dir, Prompt: String;
begin
  Result := True;
  if not DetectPreviousInstall(Ver, Dir) then
    Exit;
  DetectedVersion := Ver;
  DetectedDir := Dir;
  if Dir = '' then
    Dir := '（未记录安装位置）';
  if Ver = '{#MyAppVersion}' then
    Prompt := '检测到 Kwey ' + Ver + ' 已安装：' + #13#10 + Dir + #13#10 + #13#10 +
      '继续将重新安装/修复该版本；点“否”退出安装。'
  else
    Prompt := '检测到 Kwey 已安装（版本 ' + Ver + '）：' + #13#10 + Dir + #13#10 + #13#10 +
      '继续将升级到 ' + '{#MyAppVersion}' + '；点“否”退出安装。';
  if MsgBox(Prompt, mbConfirmation, MB_YESNO) <> IDYES then
    Result := False;
end;

// 自定义安装位置：沿用上次安装目录（UsePreviousAppDir 通常已处理；
// 这里兼容“标记存在但 Inno 卸载项缺失”的情况）。
procedure InitializeWizard();
begin
  if (DetectedDir <> '') and FileExists(DetectedDir + '\{#MyAppExeName}') then
    WizardForm.DirEdit.Text := DetectedDir;
end;

// 卸载时提醒：笔记在 vault 目录里，卸载不会删除；模型缓存也保留
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if MsgBox('卸载完成。' + #13#10 + #13#10 +
      '你的笔记（vault 目录）与模型缓存（%LOCALAPPDATA%\Kwey）均已保留，' +
      '如需彻底清理请手动删除。', mbInformation, MB_OK) = IDOK then
    begin
    end;
  end;
end;
