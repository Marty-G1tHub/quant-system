[CmdletBinding()]
param([string]$Python = "")
$ErrorActionPreference = "Stop"
function Assert-NativeSuccess([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step 失败，退出码 $LASTEXITCODE" }
}
$Root = Split-Path -Parent $PSScriptRoot
if (-not $Python) {
    $Python = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $Python) { $Python = (Get-Command py -ErrorAction Stop).Source }
}
if ($Python.EndsWith("py.exe")) { & $Python -3 -m venv (Join-Path $Root ".venv") }
else { & $Python -m venv (Join-Path $Root ".venv") }
Assert-NativeSuccess "创建虚拟环境"
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
& $VenvPython -m pip install --upgrade pip setuptools wheel
Assert-NativeSuccess "升级基础安装工具"
& $VenvPython -m pip install -r (Join-Path $Root "requirements.txt")
Assert-NativeSuccess "安装运行依赖"
& $VenvPython -m pip install -e "$Root[dev]"
Assert-NativeSuccess "安装项目与开发依赖"
if (-not (Test-Path (Join-Path $Root ".env"))) { Copy-Item (Join-Path $Root ".env.example") (Join-Path $Root ".env") }
& (Join-Path $PSScriptRoot "init_project.ps1")
Assert-NativeSuccess "初始化项目"
Write-Host "安装完成。Python: $VenvPython"
