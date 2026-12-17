#define MyAppName "极巨大冒险助手"
#ifndef MyVersion
  #define MyVersion "0.1.1"
#endif
#ifndef OutputDir
  #define OutputDir "..\release"
#endif
#ifndef MyVersionInfo
  #define MyVersionInfo "0.1.1.0"
#endif
#define MyAppPublisher "MaxLairHelper contributors"
#define MyAppExeName "极巨大冒险助手.exe"
#define MyAppURL "https://github.com/junlifun/max-lair-helper"

[Setup]
AppId={{7D2E4B9A-3C71-4F0E-9B1A-6C5D8E2F4A10}
AppName={#MyAppName}
AppVersion={#MyVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename={#MyAppName}-{#MyVersion}-安装版
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
VersionInfoVersion={#MyVersionInfo}
SetupIconFile=..\resources\app.ico
CloseApplications=no
RestartApplications=no
UsePreviousAppDir=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; Flags: unchecked

[Files]
Source: "stage\MaxLairHelper\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
function FindWindowW(lpClassName, lpWindowName: String): THandle;
  external 'FindWindowW@user32.dll stdcall';
function FindWindowExW(hWndParent, hWndChildAfter: THandle; lpClassName, lpWindowName: String): THandle;
  external 'FindWindowExW@user32.dll stdcall';
function GetWindowThreadProcessId(hWnd: THandle; var lpdwProcessId: DWORD): DWORD;
  external 'GetWindowThreadProcessId@user32.dll stdcall';

var
  DeleteUserData: Boolean;

function TargetDirRunning(): Boolean;
var
  Locator, Service, Processes, Process: Variant;
  I: Integer;
  Target, Cmd: String;
begin
  Result := False;
  Target := ExpandConstant('{app}');
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('', 'root\CIMV2');
    Processes := Service.ExecQuery(
      'SELECT CommandLine FROM Win32_Process WHERE Name="pythonw.exe" OR Name="python.exe"');
    for I := 0 to Processes.Count - 1 do
    begin
      Process := Processes.Item(I);
      Cmd := Process.CommandLine;
      if (Cmd <> '') and (Pos(Target, Cmd) > 0) then
      begin
        Result := True;
        Exit;
      end;
    end;
  except
    { WMI 不可用就只靠窗口标题 }
  end;
end;

function IsExplorerWindow(hWnd: THandle): Boolean;
var
  Locator, Service, Processes, Process: Variant;
  Pid: DWORD;
  ProcName: String;
begin
  Result := False;
  Pid := 0;
  GetWindowThreadProcessId(hWnd, Pid);
  if Pid = 0 then
    Exit;
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('', 'root\CIMV2');
    Processes := Service.ExecQuery(
      'SELECT Name FROM Win32_Process WHERE ProcessId=' + IntToStr(Pid));
    if Processes.Count > 0 then
    begin
      Process := Processes.Item(0);
      ProcName := Process.Name;
      ProcName := LowerCase(ProcName);
      Result := (ProcName = 'explorer.exe');
    end;
  except
    { WMI 失败时不忽略窗口，按仍在运行处理更安全 }
  end;
end;

function FindAppWindow(): THandle;
var
  H: THandle;
begin
  Result := 0;
  H := FindWindowW('', '极巨大冒险助手');
  while H <> 0 do
  begin
    { Windows 11 的任务栏 TabProxyWindow 也使用同名标题，但属于 explorer，
      不是程序本身；否则安装包会误报程序在运行。 }
    if not IsExplorerWindow(H) then
    begin
      Result := H;
      Exit;
    end;
    H := FindWindowExW(0, H, '', '极巨大冒险助手');
  end;
end;

procedure StopTargetProcesses();
var
  Locator, Service, Processes, Process: Variant;
  I: Integer;
  Target, Cmd: String;
begin
  Target := ExpandConstant('{app}');
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('', 'root\CIMV2');
    Processes := Service.ExecQuery(
      'SELECT CommandLine FROM Win32_Process WHERE Name="pythonw.exe" OR Name="python.exe"');
    for I := 0 to Processes.Count - 1 do
    begin
      Process := Processes.Item(I);
      Cmd := Process.CommandLine;
      if (Cmd <> '') and (Pos(Target, Cmd) > 0) then
        Process.Terminate(0);
    end;
  except
    { WMI 不可用就交给安装器正常流程 }
  end;
end;

function InitializeSetup(): Boolean;
var
  I: Integer;
begin
  Result := False;

  { 程序自己从设置里点更新时：先等它自己完成退出，而不是安装器强关。
    手动双击安装包时如果程序还开着，等 20 秒后提示手动关闭。 }
  for I := 1 to 40 do
  begin
    if FindAppWindow() = 0 then
      Break;
    Sleep(500);
  end;

  if FindAppWindow() <> 0 then
  begin
    MsgBox('检测到「极巨大冒险助手」还在运行。' + #13#10 + #13#10 +
           '请先在程序里停止任务并关闭窗口，再重新运行安装包。' + #13#10 +
           '这样不会再出现“正在关闭应用程序”后回滚。',
           mbError, MB_OK);
    Exit;
  end;

  { 这里不能读取安装目录常量：向导初始化时它还不存在。
    清理目标目录子进程放到 PrepareToInstall，那里已经初始化。 }
  Result := True;
end;
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Locator, Service, Processes, Process: Variant;
  I: Integer;
  Target, Cmd: String;
begin
  Result := '';
  Target := ExpandConstant('{app}');
  { 主窗口已经由 InitializeSetup 等到退出；这里清掉目标目录残留的
    python/pythonw 子进程，避免它们占着文件导致安装回滚。 }
  if FindAppWindow() = 0 then
  begin
    StopTargetProcesses();
    Sleep(800);
  end;
  { 最可靠的一层：按窗口标题直接确认程序是否还开着。
    WMI 的 CommandLine 在某些机器上会被安全软件限制，不能只靠它。 }
  if FindAppWindow() <> 0 then
  begin
    Result := '极巨大冒险助手还开着。请先退出程序，再安装。';
    Exit;
  end;
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('', 'root\CIMV2');
    Processes := Service.ExecQuery(
      'SELECT CommandLine FROM Win32_Process WHERE Name="pythonw.exe" OR Name="python.exe"');
    for I := 0 to Processes.Count - 1 do
    begin
      Process := Processes.Item(I);
      Cmd := Process.CommandLine;
      if (Cmd <> '') and (Pos(Target, Cmd) > 0) then
      begin
        Result := '目标目录里的程序正在运行。请先退出极巨大冒险助手，再安装到这个目录。';
        Exit;
      end;
    end;
  except
    { WMI 不可用时继续，让安装器按原流程处理 }
  end;
end;

function InitializeUninstall(): Boolean;
var
  Answer: Integer;
begin
  DeleteUserData := False;

  { 静默卸载默认保留数据；/DELETEUSERDATA 才静默删除。 }
  if UninstallSilent then
  begin
    DeleteUserData := Pos('/DELETEUSERDATA', Uppercase(GetCmdTail)) > 0;
    Result := True;
    Exit;
  end;

  Answer := MsgBox(
    '卸载程序会删除极巨大冒险助手的程序文件。' + #13#10 + #13#10 +
    '是否同时删除用户数据？' + #13#10 +
    '是：保留设置、方案、截图、日志、图片缓存（推荐）' + #13#10 +
    '否：删除全部用户数据（设置、方案、截图、日志、密钥、图片缓存）' + #13#10 +
    '取消：停止卸载',
    mbConfirmation, MB_YESNOCANCEL);

  if Answer = IDCANCEL then
  begin
    Result := False;
    Exit;
  end;

  if Answer = IDNO then
  begin
    if MsgBox(
      '确定删除全部用户数据？' + #13#10 + #13#10 +
      '包括方案、截图、日志、密钥、图片缓存。' + #13#10 +
      '删除后无法恢复。',
      mbConfirmation, MB_YESNO) = IDYES then
      DeleteUserData := True
    else
      DeleteUserData := False;
  end;

  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DeleteUserData then
    DelTree(ExpandConstant('{localappdata}\MaxLairHelper'), True, True, True);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    SaveStringToFile(ExpandConstant('{app}\.installed'), 'installed', False);
end;
