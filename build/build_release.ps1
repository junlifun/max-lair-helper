# -*- coding: utf-8 -*-
param(
  [string]$Version = "0.1.0",
  [string]$PythonExe = "",
  [switch]$PortableOnly
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$BuildDir = Join-Path $Root "build"
$StageRoot = Join-Path $BuildDir "stage"
$Stage = Join-Path $StageRoot "MaxLairHelper"
$ReleaseDir = Join-Path $Root "release"
$AppName = "MaxLairHelper"
$Owner = "junlifun"
$Repo = "max-lair-helper"

function Fail($msg) { throw $msg }
function Copy-Tree($src, $dst) {
  if (-not (Test-Path $src)) { return }
  New-Item -ItemType Directory -Path $dst -Force | Out-Null
  Copy-Item (Join-Path $src "*") $dst -Recurse -Force
}

if (-not $PythonExe) {
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if (-not $cmd) { Fail "Python not found. Pass -PythonExe." }
  $PythonExe = $cmd.Source
}
$PythonHome = Split-Path -Parent $PythonExe
Write-Host "Python: $PythonExe"

# 独立构建 venv：只装发布需要的包，避免把系统里 PySide6 等无关大包打进便携版
$Venv = Join-Path $BuildDir "venv"
$VenvPy = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
  Write-Host "创建构建 venv..."
  & $PythonExe -m venv $Venv
}
if (-not (Test-Path (Join-Path $Venv "Lib\site-packages\flask"))) {
  Write-Host "安装主程序依赖..."
  & $VenvPy -m pip install -r (Join-Path $Root "requirements.txt")
}
if (-not (Test-Path (Join-Path $Venv "Lib\site-packages\trio"))) {
  Write-Host "安装开房依赖..."
  Push-Location (Join-Path $Root "vendor\pokeldn")
  try { & $VenvPy -m pip install -r requirements.txt } finally { Pop-Location }
}

$appVersion = (Select-String -Path (Join-Path $Root "app.py") -Pattern 'APP_VERSION\s*=\s*"([^"]+)"').Matches.Groups[1].Value
if ($appVersion -ne $Version) { Fail "版本不一致：app.py=$appVersion，构建=$Version" }

if (Test-Path $StageRoot) { Remove-Item $StageRoot -Recurse -Force }
New-Item -ItemType Directory -Path $Stage -Force | Out-Null
New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null

Write-Host "复制程序文件..."
foreach ($file in @("app.py", "launcher.py", "requirements.txt", "requirements-host.txt",
                    "README.md", "LICENSE", "LICENSES.md", "AGENTS.md")) {
  Copy-Item (Join-Path $Root $file) (Join-Path $Stage $file) -Force
}
foreach ($dir in @("core", "ui", "resources", "vendor", "docs")) {
  Copy-Tree (Join-Path $Root $dir) (Join-Path $Stage $dir)
}
Get-ChildItem $Stage -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
Get-ChildItem $Stage -Recurse -File -Include "*.pyc" | Remove-Item -Force
if (Test-Path (Join-Path $Stage "resources\keys")) { Remove-Item (Join-Path $Stage "resources\keys") -Recurse -Force }
if (Test-Path (Join-Path $Stage "data")) { Remove-Item (Join-Path $Stage "data") -Recurse -Force }

Write-Host "复制 Python 运行时..."
$Runtime = Join-Path $Stage "runtime"
New-Item -ItemType Directory -Path $Runtime -Force | Out-Null
foreach ($file in @("python.exe", "pythonw.exe", "python3.dll", "python313.dll",
                    "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt")) {
  $src = Join-Path $PythonHome $file
  if (Test-Path $src) { Copy-Item $src (Join-Path $Runtime $file) -Force }
}
Copy-Tree (Join-Path $PythonHome "DLLs") (Join-Path $Runtime "DLLs")
# 复制标准库，排除 site-packages（site-packages 单独合并）
robocopy (Join-Path $PythonHome "Lib") (Join-Path $Runtime "Lib") /E /XD (Join-Path $PythonHome "Lib\site-packages") (Join-Path $PythonHome "Lib\test") (Join-Path $PythonHome "Lib\idlelib") /NFL /NDL /NJH /NJS | Out-Null
New-Item -ItemType Directory -Path (Join-Path $Runtime "Lib\site-packages") -Force | Out-Null

Write-Host "复制构建 venv 的 site-packages..."
$destSite = Join-Path $Runtime "Lib\site-packages"
$sourceSite = Join-Path $Venv "Lib\site-packages"
$rcArgs = @($sourceSite, $destSite, "/E", "/XF", "*.pyc", "/NFL", "/NDL", "/NJH", "/NJS")
& robocopy @rcArgs | Out-Null
$excludeNames = @("pip", "setuptools", "wheel", "PyInstaller", "pytest", "_pytest")
foreach ($name in $excludeNames) {
  $p = Join-Path $destSite $name
  if (Test-Path $p) { Remove-Item $p -Recurse -Force }
  Get-ChildItem $destSite -Directory -Filter "$name-*" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
}
Get-ChildItem $destSite -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
Get-ChildItem $destSite -Recurse -Directory -Filter "tests" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
# ldn 是 editable 安装，复制时路径会失效；直接把 vendor/LDN 的源码放进去
$ldnSrc = Join-Path $Root "vendor\pokeldn\vendor\LDN\ldn"
if (Test-Path $ldnSrc) {
  Remove-Item (Join-Path $destSite "ldn") -Recurse -Force -ErrorAction SilentlyContinue
  Copy-Item $ldnSrc (Join-Path $destSite "ldn") -Recurse -Force
  Remove-Item (Join-Path $destSite "__editable__.ldn-*.pth") -Force -ErrorAction SilentlyContinue
  Remove-Item (Join-Path $destSite "__editable___ldn_*_finder.py") -Force -ErrorAction SilentlyContinue
}

Write-Host "编译启动器..."
$launcherWork = Join-Path $BuildDir "launcher-work"
$launcherSpec = Join-Path $BuildDir "launcher-spec"
if (Test-Path $launcherWork) { Remove-Item $launcherWork -Recurse -Force }
if (Test-Path $launcherSpec) { Remove-Item $launcherSpec -Recurse -Force }
& $PythonExe -m PyInstaller --noconfirm --clean --onefile --noconsole --name $AppName `
  --distpath $Stage --workpath $launcherWork --specpath $launcherSpec `
  (Join-Path $Root "launcher.py") | Out-Null
if (-not (Test-Path (Join-Path $Stage "$AppName.exe"))) { Fail "launcher 编译失败" }

@"
@echo off
cd /d "%~dp0"
start "" "%~dp0$AppName.exe"
"@ | Set-Content -Encoding ascii (Join-Path $Stage "Start.bat")

Write-Host "生成安装包..."
$setup = Join-Path $ReleaseDir "$AppName-$Version-Setup.exe"
if (-not $PortableOnly) {
  $iscc = @(
    (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
    (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
  ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
  if (-not $iscc) { Fail "未找到 Inno Setup 6 的 ISCC.exe" }
  & $iscc "/DMyVersion=$Version" (Join-Path $BuildDir "installer.iss")
  if ($LASTEXITCODE -ne 0) { Fail "Inno Setup 失败" }
}

Write-Host "生成 portable ZIP / update.json / SHA256..."
& $PythonExe (Join-Path $BuildDir "make_artifacts.py") --version $Version --stage $Stage --release $ReleaseDir --root $Root --owner $Owner --repo $Repo
if ($LASTEXITCODE -ne 0) { Fail "make_artifacts.py 失败" }

Write-Host ""
Write-Host "完成："
Get-ChildItem $ReleaseDir | Select-Object Name, Length | Format-Table -AutoSize

exit 0
