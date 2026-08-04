[CmdletBinding()]
param([string]$TaskFolder = "\QuantSystem\")
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Runner = Join-Path $PSScriptRoot "run_job.ps1"
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$PowerShell = (Get-Command powershell.exe -ErrorAction Stop).Source
$Jobs = @(
    @{Task="MorningSync"; Job="morning-sync"; Config="morning_sync"},
    @{Task="PlanExits"; Job="plan-exits"; Config="plan_exits"},
    @{Task="SubmitExitAuction"; Job="submit-exit-auction"; Config="submit_exit_auction"},
    @{Task="CheckExitAuction"; Job="check-exit-auction"; Config="check_exit_auction"},
    @{Task="FallbackExit"; Job="fallback-exit"; Config="fallback_exit"},
    @{Task="MorningReconcile"; Job="morning-reconcile"; Config="morning_reconcile"},
    @{Task="UpdateSnapshot"; Job="update-snapshot"; Config="update_snapshot"},
    @{Task="UpdateReferenceData"; Job="update-reference-data"; Config="update_reference_data"},
    @{Task="GenerateSignals"; Job="generate-signals"; Config="generate_signals"},
    @{Task="ExecuteBuy"; Job="execute-buy"; Config="execute_buy"},
    @{Task="CloseUpdate"; Job="close-update"; Config="close_update"},
    @{Task="MarketEOD"; Job="market-eod"; Config="market_eod"},
    @{Task="EOD"; Job="eod"; Config="eod"},
    @{Task="Backup"; Job="backup"; Config="backup"}
)
$ConfigJson = Push-Location $Root -PassThru | ForEach-Object {
    try {
        & $Python -c "import json; from quant_system.settings import load_settings; s=load_settings(); print(json.dumps({'schedule': s.schedule, 'market': s.market.model_dump(mode='json')}))"
    } finally { Pop-Location }
}
if ($LASTEXITCODE -ne 0 -or -not $ConfigJson) { throw "无法读取 YAML 调度配置" }
$Config = $ConfigJson | ConvertFrom-Json
$Settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 3) -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
$Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Highest
foreach ($Item in $Jobs) {
    $Window = if ($Item.Config) { $Config.schedule.jobs.PSObject.Properties[$Item.Config].Value } else { $null }
    $TimeText = if ($Window) { $Window.time } else { $Item.Time }
    if (-not $TimeText) { throw "任务 $($Item.Task) 缺少 time 配置" }
    $At = [datetime]::Today.Add([timespan]::Parse($TimeText))
    $Action = New-ScheduledTaskAction -Execute $PowerShell -Argument ("-NoProfile -ExecutionPolicy Bypass -File `"{0}`" -Name `"{1}`"" -f $Runner,$Item.Job) -WorkingDirectory $Root
    $Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At $At
    $Task = New-ScheduledTask -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal -Description "A股量化独立批处理：$($Item.Job)"
    Register-ScheduledTask -TaskPath $TaskFolder -TaskName $Item.Task -InputObject $Task -Force | Out-Null
}
$MarketTimes = [System.Collections.Generic.HashSet[string]]::new()
$Interval = [int]$Config.schedule.jobs.market_realtime.interval_minutes
if ($Interval -le 0) { throw "market_realtime.interval_minutes 必须大于 0" }
foreach ($Session in $Config.market.realtime_sessions) {
    $Parts = [string]$Session -split "-"
    if ($Parts.Count -ne 2) { throw "无效 realtime_sessions 配置: $Session" }
    $Cursor = [datetime]::Today.Add([timespan]::Parse($Parts[0]))
    $End = [datetime]::Today.Add([timespan]::Parse($Parts[1]))
    while ($Cursor -le $End) {
        [void]$MarketTimes.Add($Cursor.ToString("HH:mm"))
        $Cursor = $Cursor.AddMinutes($Interval)
    }
}
foreach ($Checkpoint in $Config.market.key_checkpoints) { [void]$MarketTimes.Add([string]$Checkpoint) }
$MarketTriggers = @($MarketTimes | Sort-Object | ForEach-Object {
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At ([datetime]::Today.Add([timespan]::Parse($_)))
})
$MarketAction = New-ScheduledTaskAction -Execute $PowerShell -Argument ("-NoProfile -ExecutionPolicy Bypass -File `"{0}`" -Name `"market-realtime`"" -f $Runner) -WorkingDirectory $Root
$MarketTask = New-ScheduledTask -Action $MarketAction -Trigger $MarketTriggers -Settings $Settings -Principal $Principal -Description "A股量化 0.3 今日大盘分时分析；每次独立启动后退出"
Register-ScheduledTask -TaskPath $TaskFolder -TaskName "MarketRealtime" -InputObject $MarketTask -Force | Out-Null
Get-ScheduledTask -TaskPath $TaskFolder | Select-Object TaskPath,TaskName,State
Write-Host "任务已幂等注册；S4U 模式允许用户未登录运行，WakeToRun/StartWhenAvailable/失败重试已启用。"
