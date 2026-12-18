# -*- coding: utf-8 -*-
param(
  [string]$Version = "0.3.16",
  [string]$RuntimeId = "py313",
  [string]$PythonExe = "",
  [switch]$PortableOnly,
  [string]$BasePackage = "",
  [string]$OutputDir = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$BuildDir = Join-Path $Root "build"
$StageRoot = Join-Path $BuildDir "stage"
$StageName = "MaxLairHelper"
$Stage = Join-Path $StageRoot $StageName
$DisplayName = "极巨大冒险助手"
if (-not $OutputDir) {
  # 公开源码保持通用默认目录：源码目录的上一级/release。
  $OutputDir = Join-Path (Split-Path -Parent $Root) "release"
}
$ReleaseDir = $OutputDir

function Fail($msg) { throw $msg }
function Copy-Tree($src, $dst) {
  if (-not (Test-Path $src)) { return }
  New-Item -ItemType Directory -Path $dst -Force | Out-Null
  Copy-Item (Join-Path $src "*") $dst -Recurse -Force
}

if (-not $PythonExe) {
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if (-not $cmd) { Fail "找不到 Python，请传 -PythonExe。" }
  $PythonExe = $cmd.Source
}
$PythonHome = Split-Path -Parent $PythonExe
Write-Host "Python: $PythonExe"

$appVersion = (Select-String -Path (Join-Path $Root "app.py") -Pattern 'APP_VERSION\s*=\s*"([^"]+)"').Matches.Groups[1].Value
if ($appVersion -ne $Version) { Fail "版本不一致：app.py=$appVersion，构建=$Version" }

New-Item -ItemType Directory -Path $ReleaseDir -Force | Out-Null
if (-not $BasePackage) {
  $candidate = Join-Path $ReleaseDir "$DisplayName-$Version-便携版.zip"
  if (-not (Test-Path $candidate)) {
    $candidate = Get-ChildItem $ReleaseDir -File -Filter "$DisplayName-*-便携版.zip" -ErrorAction SilentlyContinue |
      Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
  }
  if ($candidate -and (Test-Path $candidate)) {
    $BasePackage = Join-Path $BuildDir "base-package.zip"
    Copy-Item $candidate $BasePackage -Force
    Write-Host "使用上一版本地便携包作为基础：$candidate"
  }
}
Get-ChildItem $ReleaseDir -File -ErrorAction SilentlyContinue |
  Where-Object { $_.Name -like "$DisplayName-*" } | Remove-Item -Force

if (Test-Path $StageRoot) { Remove-Item $StageRoot -Recurse -Force }
New-Item -ItemType Directory -Path $StageRoot -Force | Out-Null

if ($BasePackage) {
  if (-not (Test-Path $BasePackage)) { Fail "基础包不存在：$BasePackage" }
  Write-Host "从基础包展开：$BasePackage"
  Expand-Archive -LiteralPath $BasePackage -DestinationPath $StageRoot -Force
  $first = Get-ChildItem $StageRoot -Directory | Select-Object -First 1
  if (-not $first) { Fail "基础包为空" }
  if ($first.Name -ne $StageName) { Rename-Item $first.FullName $StageName }
} else {
  # 没有基础包时才完整复制运行时
  $Venv = Join-Path $BuildDir "venv"
  $VenvPy = Join-Path $Venv "Scripts\python.exe"
  if (-not (Test-Path $VenvPy)) {
    Write-Host "创建构建 venv..."
    & $PythonExe -m venv $Venv
  }
  if (-not (Test-Path (Join-Path $Venv "Lib\site-packages\flask"))) {
    & $VenvPy -m pip install -r (Join-Path $Root "requirements.txt")
  }
  if (-not (Test-Path (Join-Path $Venv "Lib\site-packages\trio"))) {
    Push-Location (Join-Path $Root "vendor\pokeldn")
    try { & $VenvPy -m pip install -r requirements.txt } finally { Pop-Location }
  }

  New-Item -ItemType Directory -Path $Stage -Force | Out-Null
  $Runtime = Join-Path $Stage "runtime"
  New-Item -ItemType Directory -Path $Runtime -Force | Out-Null
  foreach ($file in @("python.exe", "pythonw.exe", "python3.dll", "python313.dll",
                      "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt")) {
    $src = Join-Path $PythonHome $file
    if (Test-Path $src) { Copy-Item $src (Join-Path $Runtime $file) -Force }
  }
  Copy-Tree (Join-Path $PythonHome "DLLs") (Join-Path $Runtime "DLLs")
  robocopy (Join-Path $PythonHome "Lib") (Join-Path $Runtime "Lib") /E /XD (Join-Path $PythonHome "Lib\site-packages") (Join-Path $PythonHome "Lib\test") (Join-Path $PythonHome "Lib\idlelib") /NFL /NDL /NJH /NJS | Out-Null
  New-Item -ItemType Directory -Path (Join-Path $Runtime "Lib\site-packages") -Force | Out-Null
  $destSite = Join-Path $Runtime "Lib\site-packages"
  $rcArgs = @((Join-Path $Venv "Lib\site-packages"), $destSite, "/E", "/XF", "*.pyc", "/NFL", "/NDL", "/NJH", "/NJS")
  & robocopy @rcArgs | Out-Null
  foreach ($name in @("pip", "setuptools", "wheel", "PyInstaller", "pytest", "_pytest")) {
    $p = Join-Path $destSite $name
    if (Test-Path $p) { Remove-Item $p -Recurse -Force }
    Get-ChildItem $destSite -Directory -Filter "$name-*" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
  }
  Get-ChildItem $destSite -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
  Get-ChildItem $destSite -Recurse -Directory -Filter "tests" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
  $ldnSrc = Join-Path $Root "vendor\pokeldn\vendor\LDN\ldn"
  if (Test-Path $ldnSrc) {
    Remove-Item (Join-Path $destSite "ldn") -Recurse -Force -ErrorAction SilentlyContinue
    Copy-Item $ldnSrc (Join-Path $destSite "ldn") -Recurse -Force
    Remove-Item (Join-Path $destSite "__editable__.ldn-*.pth") -Force -ErrorAction SilentlyContinue
    Remove-Item (Join-Path $destSite "__editable___ldn_*_finder.py") -Force -ErrorAction SilentlyContinue
  }
}

$Runtime = Join-Path $Stage "runtime"
if (Test-Path $Runtime) {
  Set-Content -LiteralPath (Join-Path $Runtime ".runtime-id") -Value $RuntimeId -Encoding ascii
}

Write-Host "覆盖最新程序文件..."
if (-not (Test-Path $Stage)) { Fail "stage 不存在：$Stage" }
foreach ($file in @("app.py", "launcher.py", "requirements.txt", "requirements-host.txt",
                    "README.md", "LICENSE", "LICENSES.md", "AGENTS.md")) {
  Copy-Item (Join-Path $Root $file) (Join-Path $Stage $file) -Force
}
foreach ($dir in @("core", "ui", "resources", "docs")) {
  Copy-Tree (Join-Path $Root $dir) (Join-Path $Stage $dir)
}
# 内部工作记录绝不能进入安装包/更新包；基础包可能来自旧版，必须主动剔除。
foreach ($internalDoc in @("docs\HANDOFF.md", "docs\WORKLOG.md", "docs\PENDING.md")) {
  $staleDoc = Join-Path $Stage $internalDoc
  if (Test-Path $staleDoc) { Remove-Item $staleDoc -Force }
}
if (Test-Path (Join-Path $Root "vendor\pokeldn\bin\swsh_host.py")) {
  Copy-Item (Join-Path $Root "vendor\pokeldn\bin\swsh_host.py") `
    (Join-Path $Stage "vendor\pokeldn\bin\swsh_host.py") -Force
}
Get-ChildItem $Stage -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
Get-ChildItem $Stage -Recurse -File -Include "*.pyc" -ErrorAction SilentlyContinue | Remove-Item -Force
if (Test-Path (Join-Path $Stage "resources\keys")) { Remove-Item (Join-Path $Stage "resources\keys") -Recurse -Force }
if (Test-Path (Join-Path $Stage "data")) { Remove-Item (Join-Path $Stage "data") -Recurse -Force }

foreach ($old in @("MaxLairHelper.exe", "极巨大冒险助手.exe")) {
  $p = Join-Path $Stage $old
  if (Test-Path $p) { Remove-Item $p -Force }
}

Write-Host "编译启动器..."
$launcherWork = Join-Path $BuildDir "launcher-work"
$launcherSpec = Join-Path $BuildDir "launcher-spec"
if (Test-Path $launcherWork) { Remove-Item $launcherWork -Recurse -Force }
if (Test-Path $launcherSpec) { Remove-Item $launcherSpec -Recurse -Force }
& $PythonExe -m PyInstaller --noconfirm --clean --onefile --noconsole --name $DisplayName `
  --icon (Join-Path $Root "resources\app.ico") `
  --distpath $Stage --workpath $launcherWork --specpath $launcherSpec `
  (Join-Path $Root "launcher.py") | Out-Null
if (-not (Test-Path (Join-Path $Stage "$DisplayName.exe"))) { Fail "launcher 编译失败" }

@"
@echo off
cd /d "%~dp0"
start "" "%~dp0$DisplayName.exe"
"@ | Set-Content -Encoding ascii (Join-Path $Stage "Start.bat")

Write-Host "生成安装包..."
if (-not $PortableOnly) {
  $iscc = @(
    (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
    (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"),
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
  ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
  if (-not $iscc) { Fail "未找到 Inno Setup 6 的 ISCC.exe" }
  $nums = [regex]::Matches($Version, '\d+') | ForEach-Object { [int]$_.Value }
  $vmajor = if ($nums.Count -ge 1) { $nums[0] } else { 0 }
  $vminor = if ($nums.Count -ge 2) { $nums[1] } else { 0 }
  $vpatch = if ($nums.Count -ge 3) { $nums[2] } else { 0 }
  $vbuild = if ($nums.Count -ge 4) { $nums[3] } else { 0 }
  $versionInfo = "$vmajor.$vminor.$vpatch.$vbuild"
  & $iscc "/DMyVersion=$Version" "/DMyVersionInfo=$versionInfo" "/DOutputDir=$ReleaseDir" (Join-Path $BuildDir "installer.iss")
  if ($LASTEXITCODE -ne 0) { Fail "Inno Setup 失败" }
}

Write-Host "生成本地最新包..."
& $PythonExe (Join-Path $BuildDir "make_artifacts.py") --version $Version --stage $Stage --release $ReleaseDir --root $Root --display-name $DisplayName --fixed --no-manifest
if ($LASTEXITCODE -ne 0) { Fail "make_artifacts.py 失败" }
& $PythonExe (Join-Path $BuildDir "make_app_package.py") --stage $Stage --release $ReleaseDir --display-name $DisplayName --version $Version
if ($LASTEXITCODE -ne 0) { Fail "make_app_package.py 失败" }
$appZip = Join-Path $ReleaseDir "$DisplayName-$Version-程序更新.zip"
if (Test-Path $appZip) {
  $appHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $appZip).Hash.ToLower()
  Add-Content -Encoding utf8 (Join-Path $ReleaseDir "SHA256SUMS.txt") "$appHash  $(Split-Path $appZip -Leaf)"
}

Write-Host ""
Write-Host "完成："
Get-ChildItem $ReleaseDir -File | Where-Object { $_.Name -like "$DisplayName-*" -or $_.Name -eq "SHA256SUMS.txt" } |
  Select-Object Name, Length | Format-Table -AutoSize

exit 0
