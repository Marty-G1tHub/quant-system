[CmdletBinding()]
param([switch]$NoBrowser, [switch]$NoSchedule, [int]$Port = 0)

$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Runtime = Join-Path $Root "runtime"
$Logs = Join-Path $Root "logs"
$LauncherLog = Join-Path $Logs ("launcher_{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
New-Item -ItemType Directory -Force -Path $Runtime,$Logs | Out-Null
if (-not (Test-Path -LiteralPath $Python)) { throw "Virtual environment missing; run scripts\install.ps1 first." }
$Probe = & $Python -c "import sys; print(sys.executable)" 2>&1
if ($LASTEXITCODE -ne 0) {
    throw ("Virtual environment is broken (python exit $LASTEXITCODE). " +
        "Re-run scripts\install.ps1 with a local Python 3.12. Detail: $Probe")
}

function Write-LauncherLog([string]$Message) {
    $Line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz"),$Message
    $Line | Add-Content -LiteralPath $LauncherLog -Encoding UTF8
    Write-Host $Line
}

function Invoke-PythonLogged([string[]]$Arguments) {
    $Token = [guid]::NewGuid().ToString("N")
    $StdOut = Join-Path $Runtime ("launcher_stdout_{0}.tmp" -f $Token)
    $StdErr = Join-Path $Runtime ("launcher_stderr_{0}.tmp" -f $Token)
    try {
        # Redirect at the process boundary so Windows PowerShell 5.1 never converts
        # normal Python logging on stderr into a NativeCommandError record.
        $Process = Start-Process -FilePath $Python -ArgumentList $Arguments `
            -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $StdOut `
            -RedirectStandardError $StdErr -Wait -PassThru
        foreach ($Path in @($StdOut, $StdErr)) {
            if (Test-Path -LiteralPath $Path) {
                Get-Content -LiteralPath $Path -Encoding UTF8 |
                    Add-Content -LiteralPath $LauncherLog -Encoding UTF8
            }
        }
        return [int]$Process.ExitCode
    } finally {
        Remove-Item -LiteralPath $StdOut, $StdErr -Force -ErrorAction SilentlyContinue
    }
}

function Invoke-PythonCapture([string]$Code) {
    $PreviousErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $Output = @(& $Python -c $Code 2>> $LauncherLog)
        $ExitCode = if ($null -eq $LASTEXITCODE) { 1 } else { [int]$LASTEXITCODE }
        return [pscustomobject]@{ ExitCode = $ExitCode; Output = $Output }
    } finally {
        $ErrorActionPreference = $PreviousErrorActionPreference
    }
}

Push-Location $Root
try {
    Write-LauncherLog "Starting local dashboard"
    & $PSScriptRoot\start_dashboard.ps1 -Port $Port -NoBrowser 2>&1 |
        Out-File -LiteralPath $LauncherLog -Append -Encoding UTF8

    # Open the page as soon as health checks pass. Scheduling and data refresh may
    # continue in the hidden launcher without making the shortcut appear unresponsive.
    if (-not $NoBrowser) {
        if ($Port -le 0) {
            $PortResult = Invoke-PythonCapture "from quant_system.settings import load_settings; print(load_settings().app.web.port)"
            if ($PortResult.ExitCode -ne 0 -or -not $PortResult.Output) { throw "Unable to read dashboard port." }
            $Port = [int]([string]($PortResult.Output | Select-Object -Last 1)).Trim()
        }
        Start-Process ("http://127.0.0.1:{0}" -f $Port)
    }

    # A failed calendar refresh never turns an unknown day into a trade day.
    $CalendarExit = Invoke-PythonLogged @("-m", "quant_system", "update-calendar")
    $ConfigResult = Invoke-PythonCapture "import json; from quant_system.settings import load_settings; s=load_settings(); print(json.dumps({'schedule':s.schedule,'market':s.market.model_dump(mode='json')}))"
    if ($ConfigResult.ExitCode -ne 0 -or -not $ConfigResult.Output) { throw "Unable to read schedule configuration." }
    $Config = ($ConfigResult.Output | Select-Object -Last 1) | ConvertFrom-Json
    $StateCode = "import json; from datetime import datetime; from quant_system.settings import load_settings; from quant_system.database import Database; from quant_system.calendar import is_trade_day; s=load_settings(); d=Database(s.database_path); n=datetime.now(); print(json.dumps({'date':n.strftime('%Y-%m-%d'),'time':n.strftime('%H:%M:%S'),'is_trade_day':is_trade_day(d,n.date()),'calendar_update_exit':$CalendarExit}))"
    $StateResult = Invoke-PythonCapture $StateCode
    if ($StateResult.ExitCode -ne 0 -or -not $StateResult.Output) { throw "Unable to read trade-day status." }
    $State = ($StateResult.Output | Select-Object -Last 1) | ConvertFrom-Json
    $UpdateTime = [timespan]::Parse([string]$Config.schedule.jobs.update_snapshot.time)
    $CurrentTime = [timespan]::Parse($State.time)
    $BeforeAfternoon = $CurrentTime -lt $UpdateTime

    $Outcome = [ordered]@{
        launched_at = (Get-Date).ToString("o")
        trade_date = $State.date
        current_time = $State.time
        is_trade_day = [bool]$State.is_trade_day
        before_afternoon_cutoff = $BeforeAfternoon
        schedule_created = $false
        refresh = "SKIPPED"
        note = ""
    }
    if (-not $State.is_trade_day) {
        $Outcome.note = "Not a trade day; no one-time tasks were created."
        Write-LauncherLog $Outcome.note
    } elseif (-not $NoSchedule -and $BeforeAfternoon) {
        Write-LauncherLog "Before $($Config.schedule.jobs.update_snapshot.time); creating remaining one-time tasks"
        & $PSScriptRoot\register_today_tasks.ps1 2>&1 |
            Out-File -LiteralPath $LauncherLog -Append -Encoding UTF8
        $Outcome.schedule_created = $true
    } elseif ($NoSchedule) {
        $Outcome.note = "Task creation skipped by parameter."
    } else {
        $Outcome.note = "Afternoon scheduling cutoff passed; no catch-up trade tasks were created."
        Write-LauncherLog $Outcome.note
    }

    # Refresh only inside configured realtime sessions.
    $InRealtimeSession = $false
    foreach ($Session in $Config.market.realtime_sessions) {
        $Parts = [string]$Session -split "-"
        if ($Parts.Count -eq 2 -and $CurrentTime -ge [timespan]::Parse($Parts[0]) -and $CurrentTime -le [timespan]::Parse($Parts[1])) { $InRealtimeSession = $true }
    }
    if ($State.is_trade_day -and $InRealtimeSession) {
        Write-LauncherLog "Refreshing realtime market analysis"
        $RealtimeExit = Invoke-PythonLogged @("-m", "quant_system", "market-realtime")
        if ($RealtimeExit -eq 0) { $Outcome.refresh = "MARKET_REALTIME" } else { $Outcome.refresh = "FAILED" }
    } elseif ($State.is_trade_day) {
        $Outcome.refresh = "NOT_IN_REALTIME_SESSION"
    }
    $Outcome | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $Runtime "launcher_state.json") -Encoding UTF8
    Write-LauncherLog "Launcher flow completed"
} finally {
    Pop-Location
}
