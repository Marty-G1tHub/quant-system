[CmdletBinding()]
param()
$ErrorActionPreference = "Continue"
Write-Host "=== 可用睡眠状态 ==="
powercfg /a
Write-Host "=== 唤醒计时器 ==="
powercfg /waketimers
Write-Host "=== QuantSystem 任务 WakeToRun ==="
Get-ScheduledTask -TaskPath "\QuantSystem\" -ErrorAction SilentlyContinue | ForEach-Object {
    [PSCustomObject]@{TaskName=$_.TaskName; WakeToRun=$_.Settings.WakeToRun; StartWhenAvailable=$_.Settings.StartWhenAvailable; MultipleInstances=$_.Settings.MultipleInstances}
}

