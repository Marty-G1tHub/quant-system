$ErrorActionPreference = "Stop"

$Launcher = Join-Path $PSScriptRoot "launch_quant_system.ps1"

function Test-DashboardHealth([int]$Port) {
    try {
        $Health = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/api/health" -f $Port) -TimeoutSec 2
        return $Health.ok -eq $true
    } catch {
        return $false
    }
}

# A 股系统默认使用配置中的 8765；如果该端口已被其他服务占用，选择备用端口。
$Port = 8765
if (-not (Test-DashboardHealth $Port)) {
    $Listener = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
    if ($Listener) {
        $Port = 0
        foreach ($Candidate in 8775..8784) {
            if (-not (Get-NetTCPConnection -State Listen -LocalPort $Candidate -ErrorAction SilentlyContinue)) {
                $Port = $Candidate
                break
            }
        }
        if ($Port -eq 0) { throw "8765 和备用端口 8775-8784 均不可用。" }
    }
}

& $Launcher -Port $Port
