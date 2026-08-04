[CmdletBinding(SupportsShouldProcess=$true, ConfirmImpact="Medium")]
param([string]$TaskFolder = "\QuantSystem\")
$ErrorActionPreference = "Stop"
$Tasks = Get-ScheduledTask -TaskPath $TaskFolder -ErrorAction SilentlyContinue
foreach ($Task in $Tasks) {
    if ($PSCmdlet.ShouldProcess("$TaskFolder$($Task.TaskName)", "Unregister task")) {
        Unregister-ScheduledTask -TaskPath $TaskFolder -TaskName $Task.TaskName -Confirm:$false
    }
}
Write-Host "QuantSystem tasks unregistered. Project data was not deleted."
