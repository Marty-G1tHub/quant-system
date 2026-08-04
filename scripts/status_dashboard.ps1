[CmdletBinding()]
param()
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$PidFile = Join-Path $Root "runtime\dashboard.json"
Push-Location $Root
try {
    $ConfiguredPort = & $Python -c "from quant_system.settings import load_settings; print(load_settings().app.web.port)"
    if ($LASTEXITCODE -ne 0) { throw "Unable to load dashboard port from config." }
} finally {
    Pop-Location
}
$Url = "http://127.0.0.1:$([int]$ConfiguredPort.Trim())"
try {
    $Health = Invoke-RestMethod -Uri "$Url/api/health" -TimeoutSec 3
    $PidValue = "unknown"
    if (Test-Path -LiteralPath $PidFile) {
        $PidValue = (Get-Content -Raw -LiteralPath $PidFile | ConvertFrom-Json).pid
    }
    [pscustomobject]@{
        running = $true
        pid = $PidValue
        url = $Url
        version = $Health.version
        mode = $Health.mode
        checked_at = $Health.time
    } | Format-List
    exit 0
} catch {
    [pscustomobject]@{ running = $false; url = $Url; reason = $_.Exception.Message } | Format-List
    exit 1
}
