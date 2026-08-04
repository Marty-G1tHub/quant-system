[CmdletBinding()]
param([string]$TaskFolder = "\QuantSystem\")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root "runtime"
$ManifestPath = Join-Path $Runtime "today_tasks.json"
if (-not (Test-Path -LiteralPath $ManifestPath)) {
    Write-Host "No one-time task manifest was found."
    exit 0
}
$Manifest = Get-Content -Raw -LiteralPath $ManifestPath | ConvertFrom-Json
foreach ($TaskPath in @($Manifest.created)) {
    $Name = [System.IO.Path]::GetFileName($TaskPath)
    Unregister-ScheduledTask -TaskPath $TaskFolder -TaskName $Name -Confirm:$false -ErrorAction SilentlyContinue
}
Remove-Item -LiteralPath $ManifestPath -Force
Write-Host "Removed one-time quant tasks for $($Manifest.trade_date)."
