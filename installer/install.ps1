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
.PARAMETER NoSetup
    On a first install the setup questions (camera tags, location, clock, and the offer of
    the background monitor) are asked in this window. -NoSetup skips them; they are also
    skipped on upgrades, when setup was done before, and without console input.
.PARAMETER ClassicShortcuts
    Also add the Start menu shortcuts from before the app (Run scan, Open latest report,
    Open dashboard, Run setup, Monitor status, Add note). Remembered for later upgrades;
    -ClassicShortcuts:$false removes them again.
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:ProgramFiles 'bi-doctor'),
    [string]$DataDir = (Join-Path $env:ProgramData 'bi-doctor'),
    [ValidatePattern('^\d+\.\d+\.\d+$')][string]$PythonVersion = '3.14.10',
    [string]$Wheel,
    [string]$PythonPackage,
    [switch]$NoShortcuts,
    [switch]$ClassicShortcuts,
    [switch]$NoSetup,
    [switch]$NoPath,
    [switch]$SkipSelfTest
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 3.0
# Started from PowerShell 7, Windows PowerShell 5.1 inherits 7's module path and cannot
# load its own modules (Get-FileHash "not recognized"). Use the machine's module path.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $machine = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')
    $env:PSModulePath = if ($machine) { $machine } else { Join-Path $PSHOME 'Modules' }
}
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
    $monitorTask = Stop-BiDoctorMonitor -DataDir $DataDir -InstallDir $InstallDir
}
function Restart-Monitor([switch]$Refresh) {
    if ($script:monitorTask) {
        $script:monitorTask = $null
        if ($Refresh -and (Test-Path -LiteralPath $script:shimPath)) {
            # Re-create the task with this version's settings, then start it.
            & $script:shimPath monitor install --refresh
            if ($LASTEXITCODE -eq 0) { Write-Host '  Monitor task updated and started'; return }
            Write-Warning 'Could not update the monitor task; starting the existing one.'
        }
        Enable-ScheduledTask -TaskPath '\bi-doctor\' -TaskName 'Monitor' | Out-Null
        Start-ScheduledTask -TaskPath '\bi-doctor\' -TaskName 'Monitor'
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

$script:shimPath = Join-Path $InstallDir 'bin\bidoctor.cmd'
$defaultInstall = (Join-Path $env:ProgramFiles 'bi-doctor')
if ($InstallDir.TrimEnd('\') -ne $defaultInstall) {
    # Outside Program Files the folder would inherit "Users: modify" (for example from C:\),
    # and the monitor runs its Python as SYSTEM. Lock it down before anything goes in it.
    Step "Program folder $InstallDir"
    Assert-SafeExistingFolder -Path $InstallDir
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    Set-ProgramAcl -Path $InstallDir
}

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
# Checked before anything else touches it: a folder planted by another user is refused.
Assert-SafeExistingFolder -Path $DataDir
New-PrivateFolder -Path $DataDir
foreach ($sub in @('config', 'data', 'reports', 'secret')) {
    New-PrivateFolder -Path (Join-Path $DataDir $sub)
    Reset-ChildAcl -Path (Join-Path $DataDir $sub)
}
foreach ($dir in @($DataDir) + @('config', 'data', 'reports', 'secret' | ForEach-Object { Join-Path $DataDir $_ })) {
    $problems = Get-PrivateAclProblem -Path $dir
    if ($problems.Count) { throw "Could not restrict $dir : $($problems -join '; ')" }
}

Step "Command 'bidoctor'"
New-Item -ItemType Directory -Path $bin -Force | Out-Null
$shim = Join-Path $bin 'bidoctor.cmd'
# -I (isolated mode): Python ignores PYTHON* variables and never imports from the current
# folder, so an administrator running bidoctor in Downloads cannot pick up planted code.
# BIDOCTOR_HOME is always set here, so a value a user put in their own environment is ignored.
$shimText = @(
    '@echo off',
    'setlocal',
    'set "BIDOCTOR_INSTALL=%~dp0.."',
    "set `"BIDOCTOR_HOME=$DataDir`"",
    '"%~dp0..\venv\Scripts\python.exe" -I -m bidoctor %*'
)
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
    $venvPyw = Join-Path $venv 'Scripts\pythonw.exe'
    if (-not $PSBoundParameters.ContainsKey('ClassicShortcuts')) {
        # An upgrade keeps the choice made at the last install.
        $previous = Join-Path $InstallDir 'install.json'
        if (Test-Path -LiteralPath $previous) {
            try {
                $old = Get-Content -LiteralPath $previous -Raw | ConvertFrom-Json
                if ($old.PSObject.Properties.Name -contains 'classic_shortcuts') {
                    $ClassicShortcuts = [bool]$old.classic_shortcuts
                }
            } catch { }  # an unreadable file: the default (the app only)
        }
    }
    foreach ($s in Get-ShortcutDefinition -Classic:$ClassicShortcuts) {
        $target, $arguments = $shim, $s.Arguments
        if ($s.ContainsKey('Windowless') -and $s.Windowless) {  # no console window: the same command as the shim, run by pythonw
            $target = $venvPyw
            $arguments = "-I -m bidoctor --home `"$($DataDir.TrimEnd('\'))`" $($s.Arguments)"
        }
        New-BiDoctorShortcut -Path (Join-Path $startMenu "$($s.Name).lnk") -Target $target `
            -Arguments $arguments -Description $s.Description -WorkingDirectory $InstallDir -RunAsAdmin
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
    classic_shortcuts = [bool]$ClassicShortcuts
}
$firstInstall = -not (Test-Path -LiteralPath (Join-Path $InstallDir 'install.json'))
$info | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $InstallDir 'install.json') -Encoding UTF8

if (-not $SkipSelfTest) {
    Step 'Self-test'
    & $shim selftest
    if ($LASTEXITCODE -ne 0) { throw 'Self-test failed. See the messages above.' }
}

if ($monitorTask) {
    Step 'Monitor'
    Restart-Monitor -Refresh
}
# A first install asks the setup questions here (as the old Run setup shortcut did),
# ending with the offer of the background monitor: the app cannot install it.
$setupDone = $false
$cfgFile = Join-Path $DataDir 'config\config.json'
if (Test-Path -LiteralPath $cfgFile) {
    try { $setupDone = [bool](Get-Content -LiteralPath $cfgFile -Raw | ConvertFrom-Json).setup_done } catch { }
}
if ($firstInstall -and -not $setupDone -and -not $NoSetup -and -not [Console]::IsInputRedirected) {
    Step 'Setup'
    & $shim setup
    if ($LASTEXITCODE -ne 0) { Write-Host '  Setup did not finish; the app''s Setup page has the same questions.' }
}

Write-Host ''
Write-Host "bi-doctor $version is installed." -ForegroundColor Green
Write-Host 'Start it from the Start menu (bi-doctor > bi-doctor) or run "bidoctor --help" in a new window.'
