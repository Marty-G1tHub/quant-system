[CmdletBinding()]
param([string]$Destination = "")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Launcher = Join-Path $PSScriptRoot "launch_quant_system.ps1"
$DefaultName = "A" + (-join @(
    [char]0x80A1, [char]0x5C3E, [char]0x76D8, [char]0x9009,
    [char]0x80A1, [char]0x7CFB, [char]0x7EDF
)) + ".lnk"
if (-not $Destination) { $Destination = Join-Path ([Environment]::GetFolderPath("Desktop")) $DefaultName }
$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($Destination)
$Shortcut.TargetPath = (Get-Command powershell.exe -ErrorAction Stop).Source
$Shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Launcher`""
$Shortcut.WorkingDirectory = $Root
$Shortcut.WindowStyle = 7
$Shortcut.IconLocation = "$env:SystemRoot\System32\shell32.dll,167"
$Shortcut.Description = "Open the local A-share quant dashboard and create eligible one-time tasks"
$Shortcut.Save()
Write-Host "Shortcut created: $Destination"
