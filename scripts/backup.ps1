[CmdletBinding()]
param()
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
Push-Location $Root
try { & $Python -m quant_system backup; exit $LASTEXITCODE }
finally { Pop-Location }

