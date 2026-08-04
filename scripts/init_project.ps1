[CmdletBinding()]
param()
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
foreach ($Name in @("runtime", "data", "data\cache", "logs", "reports", "backups")) {
    New-Item -ItemType Directory -Path (Join-Path $Root $Name) -Force | Out-Null
}
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw "虚拟环境不存在，请先运行 scripts\install.ps1" }
Push-Location $Root
try {
    & $Python -m quant_system init-db
    if ($LASTEXITCODE -ne 0) { throw "init-db 失败，退出码 $LASTEXITCODE" }
    & $Python -m quant_system update-calendar
    if ($LASTEXITCODE -ne 0) { throw "update-calendar 失败，退出码 $LASTEXITCODE" }
    & $Python -m quant_system doctor
    if ($LASTEXITCODE -ne 0) { throw "doctor 失败，退出码 $LASTEXITCODE" }
} finally { Pop-Location }
