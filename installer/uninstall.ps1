<#
.SYNOPSIS
    Removes bi-doctor.

.DESCRIPTION
    Removes the program folder, scheduled tasks, Start menu shortcuts and the
    PATH entry. Configuration, data and reports in %ProgramData%\bi-doctor are
    kept unless you pass -RemoveData.
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:ProgramFiles 'bi-doctor'),
    [string]$DataDir = (Join-Path $env:ProgramData 'bi-doctor'),
    [switch]$RemoveData
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 3.0
# Started from PowerShell 7, Windows PowerShell 5.1 inherits 7's module path and cannot
# load its own modules (Get-FileHash "not recognized"). Use the machine's module path.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $machine = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')
    $env:PSModulePath = if ($machine) { $machine } else { Join-Path $PSHOME 'Modules' }
}
Import-Module (Join-Path $PSScriptRoot 'BiDoctorInstall.psm1') -Force -DisableNameChecking

if (-not (Test-IsAdmin)) {
    throw 'Administrator rights are required. Use "Run as administrator" or uninstall.cmd.'
}

function Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }

Step 'Scheduled tasks'
[void](Stop-BiDoctorMonitor -DataDir $DataDir)  # lets the monitor save its last data
$tasks = @(Get-ScheduledTask -TaskPath '\bi-doctor\' -ErrorAction SilentlyContinue)
foreach ($t in $tasks) {
    Stop-ScheduledTask -InputObject $t -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -InputObject $t -Confirm:$false
    Write-Host "  Removed $($t.TaskName)"
}

Step 'Start menu shortcuts'
$startMenu = Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs\bi-doctor'
if (Test-Path -LiteralPath $startMenu) { Remove-Item -LiteralPath $startMenu -Recurse -Force }

Step 'PATH'
[void](Update-MachinePath -Entry (Join-Path $InstallDir 'bin') -Remove)

Step "Program folder $InstallDir"
if (Test-Path -LiteralPath $InstallDir) {
    $here = (Get-Location).Path
    Set-Location -LiteralPath ([IO.Path]::GetTempPath())
    Remove-Item -LiteralPath $InstallDir -Recurse -Force
    if (Test-Path -LiteralPath $here) { Set-Location -LiteralPath $here }
}

if ($RemoveData) {
    Step "Data folder $DataDir"
    if (Test-Path -LiteralPath $DataDir) { Remove-Item -LiteralPath $DataDir -Recurse -Force }
    Write-Host 'bi-doctor and all of its data have been removed.' -ForegroundColor Green
}
else {
    Write-Host 'bi-doctor has been removed.' -ForegroundColor Green
    Write-Host "Your configuration, data and reports are still in $DataDir."
    Write-Host 'Delete that folder, or run uninstall.ps1 -RemoveData, to remove them too.'
}
