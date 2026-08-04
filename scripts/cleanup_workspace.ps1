[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("CLEANUP-WORKSPACE-20260802")]
    [string]$ConfirmCleanup
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$ExpectedName = "量化-A股尾盘选股"
if ((Split-Path -Leaf $Root) -ne $ExpectedName) {
    throw "工作区名称校验失败：$Root"
}

function Assert-InRoot([string]$Path) {
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    if (-not $resolved.StartsWith($Root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw "目标越出工作区：$resolved"
    }
    return $resolved
}

function Remove-Exact([string]$Path) {
    $resolved = Assert-InRoot $Path
    if (Test-Path -LiteralPath $resolved) {
        Remove-Item -LiteralPath $resolved -Recurse -Force
        if (Test-Path -LiteralPath $resolved) { throw "删除后仍存在：$resolved" }
        $script:Removed += $resolved
    }
}

$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$ArchiveDir = Join-Path $Root "backups\cleanup_$Stamp"
$Archive = Join-Path $ArchiveDir "historical_artifacts.zip"
New-Item -ItemType Directory -Force -Path $ArchiveDir | Out-Null

$archiveTargets = @(
    (Join-Path $Root "runtime\today_tasks.json"),
    (Join-Path $Root "reports\2026-07-26"),
    (Join-Path $Root "reports\2026-07-27\candidates.csv"),
    (Join-Path $Root "reports\2026-07-27\orders.csv"),
    (Join-Path $Root "reports\2026-07-27\report.html"),
    (Join-Path $Root "reports\2026-07-27\report.json"),
    (Join-Path $Root "reports\2026-07-27\signals.csv"),
    (Join-Path $Root "reports\2026-07-27\trades.csv"),
    (Join-Path $Root "reports\2026-07-28\candidates.csv"),
    (Join-Path $Root "reports\2026-07-28\orders.csv"),
    (Join-Path $Root "reports\2026-07-28\report.html"),
    (Join-Path $Root "reports\2026-07-28\report.json"),
    (Join-Path $Root "reports\2026-07-28\signals.csv"),
    (Join-Path $Root "reports\2026-07-28\trades.csv"),
    (Join-Path $Root "reports\2026-07-29\candidates.csv"),
    (Join-Path $Root "reports\2026-07-29\orders.csv"),
    (Join-Path $Root "reports\2026-07-29\report.html"),
    (Join-Path $Root "reports\2026-07-29\report.json"),
    (Join-Path $Root "reports\2026-07-29\signals.csv"),
    (Join-Path $Root "reports\2026-07-29\trades.csv"),
    (Join-Path $Root "reports\backtest\20260726_232903"),
    (Join-Path $Root "reports\backtest\20260727_225946"),
    (Join-Path $Root "reports\backtest\20260729_014711_2026-04-29_2026-07-28"),
    (Join-Path $Root "reports\backtest\20260729_202102_2026-04-29_2026-07-28"),
    (Join-Path $Root "reports\audit\v0.1\report_artifact")
)
$existingTargets = @($archiveTargets | Where-Object { Test-Path -LiteralPath $_ })
if ($existingTargets.Count -gt 0) {
    $existingTargets | ForEach-Object { Assert-InRoot $_ | Out-Null }
    Compress-Archive -Path $existingTargets -DestinationPath $Archive -CompressionLevel Optimal
    if (-not (Test-Path -LiteralPath $Archive) -or (Get-Item -LiteralPath $Archive).Length -le 0) {
        throw "历史文件归档校验失败"
    }
}

$Removed = @()
foreach ($target in $existingTargets) { Remove-Exact $target }

$cacheTargets = @(
    (Join-Path $Root ".mypy_cache"),
    (Join-Path $Root ".pytest_cache"),
    (Join-Path $Root ".ruff_cache"),
    (Join-Path $Root ".coverage"),
    (Join-Path $Root "runtime\mypy_cache")
)
$cacheTargets += @(Get-ChildItem -Directory -Recurse -Force -LiteralPath (Join-Path $Root "src"), (Join-Path $Root "tests") -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq "__pycache__" } | ForEach-Object { $_.FullName })
$cacheTargets += @(Get-ChildItem -Directory -Force -LiteralPath (Join-Path $Root "runtime") -ErrorAction SilentlyContinue | Where-Object { $_.Name -like "pytest_*" } | ForEach-Object { $_.FullName })
foreach ($target in @($cacheTargets | Select-Object -Unique)) {
    if (Test-Path -LiteralPath $target) { Remove-Exact $target }
}

$oldBackups = @(
    (Join-Path $Root "backups\quant_system_2026-07-29_201209.db"),
    (Join-Path $Root "backups\quant_system_2026-07-29_000603.db"),
    (Join-Path $Root "backups\quant_system_2026-07-26_232906.db")
)
foreach ($target in $oldBackups) { if (Test-Path -LiteralPath $target) { Remove-Exact $target } }

[pscustomobject]@{
    root = $Root
    archive = if (Test-Path -LiteralPath $Archive) { $Archive } else { $null }
    archived_targets = $existingTargets.Count
    removed_count = $Removed.Count
    removed = $Removed
    kept = @(
        "data\quant_system.db",
        "data\cache",
        ".venv",
        "backups\pre_paper_reset_20260802_020259.db",
        "backups\quant_system_2026-08-02_021917.db",
        "reports\audit\v0.1\report_artifact.tar.gz",
        "reports\backtest\20260802_020310_2026-05-01_2026-07-31",
        "reports\backtest\20260802_021007_2026-01-01_2026-08-02"
    )
} | ConvertTo-Json -Depth 4
