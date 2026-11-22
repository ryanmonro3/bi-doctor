<#
.SYNOPSIS
    Installs or upgrades bi-doctor.

.DESCRIPTION
    Run from an elevated PowerShell (or double-click install.cmd, which asks for
    administrator rights). Re-running upgrades bi-doctor and keeps your
    configuration, data and reports.

    What it does:
      * Unpacks a private copy of Python from the official python.org NuGet
        package into the install folder and checks its Authenticode signature.
        Python is not registered with Windows and is not added to PATH.
      * Creates a virtual environment and installs bi-doctor and its
        hash-pinned dependencies.
      * Creates %ProgramData%\bi-doctor\{config,data,reports,secret}, readable
        only by SYSTEM and Administrators.
      * Adds a 'bidoctor' command (the install folder's bin directory is added
        to the machine PATH) and Start menu shortcuts.

.PARAMETER InstallDir
    Program folder. Default: %ProgramFiles%\bi-doctor

.PARAMETER DataDir
    Configuration, data and reports. Default: %ProgramData%\bi-doctor

.PARAMETER Wheel
    bi-doctor wheel to install. Default: the newest bi_doctor-*.whl next to this script.

.PARAMETER PythonPackage
    Use a local copy of the Python NuGet package instead of downloading it.
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:ProgramFiles 'bi-doctor'),
    [string]$DataDir = (Join-Path $env:ProgramData 'bi-doctor'),
    [string]$PythonVersion = '3.14.10',
    [string]$Wheel,
    [string]$PythonPackage,
    [switch]$NoShortcuts,
    [switch]$NoPath,
    [switch]$SkipSelfTest
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 3.0
Get-ChildItem -LiteralPath $PSScriptRoot -File | Unblock-File -ErrorAction SilentlyContinue
Import-Module (Join-Path $PSScriptRoot 'BiDoctorInstall.psm1') -Force -DisableNameChecking

if (-not (Test-IsAdmin)) {
    throw 'Administrator rights are required. Right-click PowerShell, choose "Run as administrator", or double-click install.cmd.'
}

function Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }

# An upgrade stops the monitor first (its Python files are in use), and starts it again
# at the end, also if the upgrade fails.
$monitorTask = $null
if (Get-ScheduledTask -TaskPath '\bi-doctor\' -TaskName 'Monitor' -ErrorAction SilentlyContinue) {
    Step 'Stopping the monitor for the upgrade'
    $monitorTask = Stop-BiDoctorMonitor -DataDir $DataDir
}
function Restart-Monitor {
    if ($script:monitorTask) {
        Enable-ScheduledTask -TaskPath '\bi-doctor\' -TaskName 'Monitor' | Out-Null
        Start-ScheduledTask -TaskPath '\bi-doctor\' -TaskName 'Monitor'
        $script:monitorTask = $null
        Write-Host '  Monitor started again'
    }
}
trap { if (Get-Command Restart-Monitor -ErrorAction SilentlyContinue) { Restart-Monitor }; break }

if (-not $Wheel) {
    $Wheel = Get-ChildItem -LiteralPath $PSScriptRoot -Filter 'bi_doctor-*.whl' |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $Wheel -or -not (Test-Path -LiteralPath $Wheel)) { throw "bi-doctor wheel not found next to install.ps1." }
$requirements = Join-Path $PSScriptRoot 'requirements.txt'

$pythonDir = Join-Path $InstallDir 'python'
$venv = Join-Path $InstallDir 'venv'
$venvPy = Join-Path $venv 'Scripts\python.exe'
$bin = Join-Path $InstallDir 'bin'
$installerCopy = Join-Path $InstallDir 'installer'
$startMenu = Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs\bi-doctor'

Step "Python $PythonVersion"
$previous = Get-PrivatePythonVersion -Destination $pythonDir
$params = @{ Version = $PythonVersion; Destination = $pythonDir }
if ($PythonPackage) { $params.PackageFile = $PythonPackage }
$basePy = Install-PrivatePython @params
if ($previous -and $previous -ne $PythonVersion -and (Test-Path -LiteralPath $venv)) {
    Write-Host "  Python changed from $previous; recreating the virtual environment"
    Remove-Item -LiteralPath $venv -Recurse -Force
}

Step 'Virtual environment'
if (-not (Test-Path -LiteralPath $venvPy)) {
    & $basePy -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Creating the virtual environment failed.' }
}

Step 'bi-doctor and dependencies'
$pipArgs = @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--quiet')
if ((Test-Path -LiteralPath $requirements) -and
    (Get-Content -LiteralPath $requirements | Where-Object { $_ -match '^[A-Za-z0-9]' })) {
    & $venvPy @pipArgs --require-hashes -r $requirements
    if ($LASTEXITCODE -ne 0) { throw 'Installing dependencies failed.' }
}
& $venvPy @pipArgs --no-deps --force-reinstall $Wheel
if ($LASTEXITCODE -ne 0) { throw 'Installing bi-doctor failed.' }
$version = (& $venvPy -c 'import bidoctor; print(bidoctor.__version__)').Trim()
Write-Host "  bi-doctor $version"

Step "Data folder $DataDir"
foreach ($sub in @('', 'config', 'data', 'reports', 'secret')) {
    New-Item -ItemType Directory -Path (Join-Path $DataDir $sub) -Force | Out-Null
}
Set-PrivateAcl -Path $DataDir
Get-ChildItem -LiteralPath $DataDir -Directory | ForEach-Object { Set-PrivateAcl -Path $_.FullName }
$problems = Get-PrivateAclProblem -Path $DataDir
if ($problems.Count) { throw "Could not restrict $DataDir : $($problems -join '; ')" }

Step "Command 'bidoctor'"
New-Item -ItemType Directory -Path $bin -Force | Out-Null
$shim = Join-Path $bin 'bidoctor.cmd'
$shimText = @(
    '@echo off',
    'setlocal',
    'set "BIDOCTOR_INSTALL=%~dp0.."',
    '"%~dp0..\venv\Scripts\python.exe" -m bidoctor %*'
)
if ($DataDir -ne (Join-Path $env:ProgramData 'bi-doctor')) {
    $shimText = $shimText[0..2] + "set `"BIDOCTOR_HOME=$DataDir`"" + $shimText[3]
}
Set-Content -LiteralPath $shim -Value $shimText -Encoding ASCII
if (-not $NoPath) {
    if (Update-MachinePath -Entry $bin) { Write-Host "  Added $bin to the machine PATH (open a new window to use it)" }
}

Step 'Uninstaller'
New-Item -ItemType Directory -Path $installerCopy -Force | Out-Null
foreach ($f in @('uninstall.ps1', 'uninstall.cmd', 'BiDoctorInstall.psm1')) {
    $src = Join-Path $PSScriptRoot $f
    if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination $installerCopy -Force }
}

if (-not $NoShortcuts) {
    Step 'Start menu shortcuts'
    if (Test-Path -LiteralPath $startMenu) { Remove-Item -LiteralPath $startMenu -Recurse -Force }
    New-Item -ItemType Directory -Path $startMenu -Force | Out-Null
    foreach ($s in Get-ShortcutDefinition) {
        New-BiDoctorShortcut -Path (Join-Path $startMenu "$($s.Name).lnk") -Target $shim `
            -Arguments $s.Arguments -Description $s.Description -WorkingDirectory $InstallDir -RunAsAdmin
    }
    $uninstallCmd = Join-Path $installerCopy 'uninstall.cmd'
    if (Test-Path -LiteralPath $uninstallCmd) {
        New-BiDoctorShortcut -Path (Join-Path $startMenu 'Uninstall bi-doctor.lnk') -Target $uninstallCmd `
            -Description 'Remove bi-doctor (keeps your data unless you choose otherwise)' -WorkingDirectory $installerCopy
    }
}

$info = [ordered]@{
    version        = $version
    python         = $PythonVersion
    installed      = (Get-Date).ToString('o')
    install_dir    = $InstallDir
    data_dir       = $DataDir
}
$info | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $InstallDir 'install.json') -Encoding UTF8

if (-not $SkipSelfTest) {
    Step 'Self-test'
    & $shim selftest
    if ($LASTEXITCODE -ne 0) { throw 'Self-test failed. See the messages above.' }
}

if ($monitorTask) {
    Step 'Monitor'
    Restart-Monitor
}

Write-Host ''
Write-Host "bi-doctor $version is installed." -ForegroundColor Green
Write-Host 'Start it from the Start menu (bi-doctor > Run scan) or run "bidoctor --help" in a new window.'
