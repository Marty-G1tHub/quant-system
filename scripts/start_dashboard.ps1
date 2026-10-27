[CmdletBinding()]
param([int]$Port = 0, [switch]$NoBrowser, [switch]$Foreground)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) { throw "Virtual environment missing; run scripts\install.ps1 first." }
# Detect broken venv shims (e.g. home Python removed after Codex/tooling cleanup).
$Probe = & $Python -c "import sys; print(sys.executable)" 2>&1
if ($LASTEXITCODE -ne 0) {
    throw ("Virtual environment is broken (python exit $LASTEXITCODE). " +
        "Re-run: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install.ps1 " +
        "-Python `"$([Environment]::GetFolderPath('LocalApplicationData'))\Programs\Python\Python312\python.exe`". " +
        "Detail: $Probe")
}
$Runtime = Join-Path $Root "runtime"
$Logs = Join-Path $Root "logs"
$PidFile = Join-Path $Runtime "dashboard.json"
New-Item -ItemType Directory -Force -Path $Runtime, $Logs | Out-Null

if ($Port -le 0) {
    Push-Location $Root
    try {
        $ConfiguredPort = & $Python -c "from quant_system.settings import load_settings; print(load_settings().app.web.port)"
        if ($LASTEXITCODE -ne 0) { throw "Unable to load dashboard port from config." }
    } finally {
        Pop-Location
    }
    $Port = [int]$ConfiguredPort.Trim()
}
if ($Port -lt 1024 -or $Port -gt 65535) { throw "Port must be between 1024 and 65535." }
$Url = "http://127.0.0.1:$Port"

function Test-DashboardHealth {
    try {
        $Value = Invoke-RestMethod -Uri "$Url/api/health" -TimeoutSec 2
        return $Value.ok -eq $true
    } catch {
        return $false
    }
}

if (Test-DashboardHealth) {
    Write-Host "Dashboard is already running: $Url"
    if (-not $NoBrowser) { Start-Process $Url }
    exit 0
}

if (Test-Path -LiteralPath $PidFile) {
    Remove-Item -LiteralPath $PidFile -Force
}
$Arguments = @("-m", "quant_system", "web", "--port", [string]$Port)
if ($Foreground) {
    Push-Location $Root
    try { & $Python @Arguments } finally { Pop-Location }
    exit $LASTEXITCODE
}

$Stamp = Get-Date -Format "yyyy-MM-dd"
$StdOut = Join-Path $Logs "dashboard_$Stamp.log"
$StdErr = Join-Path $Logs "dashboard_error_$Stamp.log"
$Process = Start-Process -FilePath $Python -ArgumentList $Arguments -WorkingDirectory $Root `
    -WindowStyle Hidden -RedirectStandardOutput $StdOut -RedirectStandardError $StdErr -PassThru
$StartedAt = $Process.StartTime.ToUniversalTime().Ticks
@{
    pid = $Process.Id
    port = $Port
    started_at_utc_ticks = $StartedAt
    url = $Url
} | ConvertTo-Json | Set-Content -LiteralPath $PidFile -Encoding UTF8

$Ready = $false
for ($Attempt = 0; $Attempt -lt 30; $Attempt++) {
    Start-Sleep -Milliseconds 500
    if (Test-DashboardHealth) { $Ready = $true; break }
    if ($Process.HasExited) { break }
}
if (-not $Ready) {
    if (-not $Process.HasExited) { Stop-Process -Id $Process.Id -Force }
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
    throw "Dashboard failed to start; inspect $StdErr"
}
Write-Host "Dashboard started in background: $Url (PID $($Process.Id))"
Write-Host "Logs: $StdOut / $StdErr"
if (-not $NoBrowser) { Start-Process $Url }
