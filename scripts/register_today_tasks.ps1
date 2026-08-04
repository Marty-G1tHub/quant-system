[CmdletBinding()]
param([string]$TaskFolder = "\QuantSystem\")

$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$Root = Split-Path -Parent $PSScriptRoot
$Runner = Join-Path $PSScriptRoot "run_job.ps1"
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$PowerShell = (Get-Command powershell.exe -ErrorAction Stop).Source
$Runtime = Join-Path $Root "runtime"
New-Item -ItemType Directory -Force -Path $Runtime | Out-Null
if (-not (Test-Path -LiteralPath $Python)) { throw "Virtual environment missing: $Python" }

Push-Location $Root
try {
    $PreviousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $ConfigJson = @(& $Python -c "import json; from quant_system.settings import load_settings; s=load_settings(); print(json.dumps({'schedule':s.schedule,'market':s.market.model_dump(mode='json')}))" 2>&1)
    $ConfigExit = if ($null -eq $LASTEXITCODE) { 1 } else { [int]$LASTEXITCODE }
    $ErrorActionPreference = $PreviousErrorActionPreference
} finally { Pop-Location }
if ($ConfigExit -ne 0 -or -not $ConfigJson) { throw "Unable to read schedule configuration." }
$Config = ($ConfigJson | Select-Object -Last 1) | ConvertFrom-Json
$Today = (Get-Date).Date
$Now = Get-Date
$DateTag = $Today.ToString("yyyyMMdd")
$TaskSettings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 3) -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 45)
$Identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$WindowsPrincipal = New-Object Security.Principal.WindowsPrincipal($Identity)
$IsAdministrator = $WindowsPrincipal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($IsAdministrator) {
    $Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Highest
    $PrincipalMode = "S4U"
} else {
    # Standard Windows users may register an InteractiveToken task without UAC.
    # It runs while this user is logged in; running the shortcut as administrator
    # upgrades it to S4U so it can also run while logged out.
    $Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    $PrincipalMode = "Interactive"
}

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

$Created = New-Object System.Collections.Generic.List[string]
$Skipped = New-Object System.Collections.Generic.List[string]
try {
foreach ($Item in $Jobs) {
    $Window = $Config.schedule.jobs.PSObject.Properties[$Item.Config].Value
    if (-not $Window.time) { throw "Job $($Item.Job) is missing its time setting." }
    $At = $Today.Add([timespan]::Parse([string]$Window.time))
    $TaskName = "Today_{0}_{1}" -f $DateTag,$Item.Task
    if ($At -le $Now) {
        [void]$Skipped.Add("$($Item.Job)@$($Window.time): scheduled time already passed")
        continue
    }
    $Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"{0}`" -Name `"{1}`"" -f $Runner,$Item.Job
    $Action = New-ScheduledTaskAction -Execute $PowerShell -Argument $Arguments -WorkingDirectory $Root
    $Trigger = New-ScheduledTaskTrigger -Once -At $At
    $Task = New-ScheduledTask -Action $Action -Trigger $Trigger -Settings $TaskSettings -Principal $Principal `
        -Description "A-share quant one-time job: $($Item.Job); default Paper; job enforces its own window"
    Register-ScheduledTask -TaskPath $TaskFolder -TaskName $TaskName -InputObject $Task -Force -ErrorAction Stop | Out-Null
    [void]$Created.Add("$TaskFolder$TaskName")
}

# Create one-time market analysis tasks from configured sessions and interval.
$Interval = [int]$Config.schedule.jobs.market_realtime.interval_minutes
if ($Interval -le 0) { throw "market_realtime.interval_minutes must be greater than zero." }
$MarketTimes = New-Object System.Collections.Generic.HashSet[string]
foreach ($Session in $Config.market.realtime_sessions) {
    $Parts = [string]$Session -split "-"
    if ($Parts.Count -ne 2) { throw "Invalid realtime session: $Session" }
    $Cursor = $Today.Add([timespan]::Parse($Parts[0]))
    $End = $Today.Add([timespan]::Parse($Parts[1]))
    while ($Cursor -le $End) {
        [void]$MarketTimes.Add($Cursor.ToString("HH:mm"))
        $Cursor = $Cursor.AddMinutes($Interval)
    }
}
foreach ($Checkpoint in $Config.market.key_checkpoints) { [void]$MarketTimes.Add([string]$Checkpoint) }
foreach ($TimeText in ($MarketTimes | Sort-Object)) {
    $At = $Today.Add([timespan]::Parse([string]$TimeText))
    if ($At -le $Now) { continue }
    $TaskName = "Today_{0}_MarketRealtime_{1}" -f $DateTag,($TimeText -replace ":","")
    $Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"{0}`" -Name `"market-realtime`"" -f $Runner
    $Action = New-ScheduledTaskAction -Execute $PowerShell -Argument $Arguments -WorkingDirectory $Root
    $Trigger = New-ScheduledTaskTrigger -Once -At $At
    $Task = New-ScheduledTask -Action $Action -Trigger $Trigger -Settings $TaskSettings -Principal $Principal `
        -Description "A-share intraday market analysis at $TimeText; isolated batch process"
    Register-ScheduledTask -TaskPath $TaskFolder -TaskName $TaskName -InputObject $Task -Force -ErrorAction Stop | Out-Null
    [void]$Created.Add("$TaskFolder$TaskName")
}

$Manifest = [ordered]@{
    trade_date = $Today.ToString("yyyy-MM-dd")
    created_at = (Get-Date).ToString("o")
    task_folder = $TaskFolder
    principal_mode = $PrincipalMode
    created = @($Created)
    skipped = @($Skipped)
}
$Manifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $Runtime "today_tasks.json") -Encoding UTF8
$Manifest | ConvertTo-Json -Depth 6
} catch {
    $RegistrationError = $_ | Out-String
    $RollbackErrors = New-Object System.Collections.Generic.List[string]
    $RolledBack = New-Object System.Collections.Generic.List[string]
    foreach ($RegisteredTask in @($Created)) {
        $RegisteredName = $RegisteredTask.Substring($TaskFolder.Length)
        try {
            Unregister-ScheduledTask -TaskPath $TaskFolder -TaskName $RegisteredName `
                -Confirm:$false -ErrorAction Stop
            [void]$RolledBack.Add($RegisteredTask)
        } catch {
            [void]$RollbackErrors.Add("$RegisteredTask : $($_.Exception.Message)")
        }
    }
    $FailureManifest = [ordered]@{
        trade_date = $Today.ToString("yyyy-MM-dd")
        failed_at = (Get-Date).ToString("o")
        task_folder = $TaskFolder
        principal_mode = $PrincipalMode
        attempted = @($Created)
        rolled_back = @($RolledBack)
        rollback_errors = @($RollbackErrors)
        error = $RegistrationError.Trim()
    }
    $FailureManifest | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath `
        (Join-Path $Runtime "today_tasks_failed.json") -Encoding UTF8
    throw
}
