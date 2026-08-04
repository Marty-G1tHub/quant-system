[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Name)
$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$LogDir = Join-Path $Root "logs"
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$Log = Join-Path $LogDir ("task_{0}_{1}.log" -f $Name,$Stamp)
Push-Location $Root
$ExitCode = 2
try {
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        throw "Virtual environment Python not found: $Python"
    }
    # Windows PowerShell 5.1 turns native stderr into NativeCommandError when
    # ErrorActionPreference=Stop. Python logging intentionally writes stderr,
    # so redirect stdout/stderr explicitly and inspect only the real exit code.
    $PreviousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $Python -m quant_system run-job --name $Name 2>&1 |
        Out-File -LiteralPath $Log -Append -Encoding UTF8
    $ExitCode = if ($null -eq $LASTEXITCODE) { 1 } else { [int]$LASTEXITCODE }
    $ErrorActionPreference = $PreviousErrorActionPreference
} catch {
    $_ | Out-String | Add-Content -Path $Log -Encoding UTF8
    $ExitCode = 2
} finally {
    Pop-Location
}
exit $ExitCode
