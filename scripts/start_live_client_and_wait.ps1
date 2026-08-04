param(
    [Parameter(Mandatory = $true)]
    [string]$ExecutablePath,
    [Parameter(Mandatory = $true)]
    [string]$ProcessName,
    [string[]]$ArgumentList = @(),
    [ValidateRange(1, 600)]
    [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"
$resolvedExecutable = (Resolve-Path -LiteralPath $ExecutablePath).Path
if (-not (Test-Path -LiteralPath $resolvedExecutable -PathType Leaf)) {
    throw "Live client executable not found: $resolvedExecutable"
}

$expectedName = [System.IO.Path]::GetFileNameWithoutExtension($ProcessName)
$running = Get-Process -Name $expectedName -ErrorAction SilentlyContinue
if (-not $running) {
    Start-Process -FilePath $resolvedExecutable -ArgumentList $ArgumentList -WorkingDirectory ([System.IO.Path]::GetDirectoryName($resolvedExecutable))
}

$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
do {
    $running = Get-Process -Name $expectedName -ErrorAction SilentlyContinue
    if ($running) {
        Write-Host "Live client is running: $ProcessName (PID $($running[0].Id))"
        Write-Host "This script does not create live_trading.lock or submit orders."
        exit 0
    }
    Start-Sleep -Seconds 1
} while ((Get-Date) -lt $deadline)

throw "Timed out waiting for live client: $ProcessName"
