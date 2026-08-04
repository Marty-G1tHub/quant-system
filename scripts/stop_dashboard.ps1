[CmdletBinding()]
param()
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$PidFile = Join-Path $Root "runtime\dashboard.json"
if (-not (Test-Path -LiteralPath $PidFile)) {
    Write-Host "Dashboard is not running (PID file not found)."
    exit 0
}
$State = Get-Content -Raw -LiteralPath $PidFile | ConvertFrom-Json
$Process = Get-Process -Id ([int]$State.pid) -ErrorAction SilentlyContinue
if (-not $Process) {
    Remove-Item -LiteralPath $PidFile -Force
    Write-Host "Removed stale dashboard PID file."
    exit 0
}
$ActualTicks = $Process.StartTime.ToUniversalTime().Ticks
if ($ActualTicks -ne [long]$State.started_at_utc_ticks) {
    Remove-Item -LiteralPath $PidFile -Force
    throw "PID was reused by another process; it was not stopped. The stale state file was removed."
}
Stop-Process -Id $Process.Id
$Process.WaitForExit(5000) | Out-Null
if (-not $Process.HasExited) { throw "Dashboard did not exit within 5 seconds; inspect PID $($Process.Id)." }
Remove-Item -LiteralPath $PidFile -Force
Write-Host "Dashboard stopped (PID $($Process.Id))."
