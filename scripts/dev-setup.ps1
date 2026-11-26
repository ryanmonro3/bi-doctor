<#
.SYNOPSIS
    Sets up a private development environment for bi-doctor.

.DESCRIPTION
    Nothing is installed system-wide:
      * Python is unpacked from the official python.org NuGet package into .python\
        (no installer, no registry entries, no PATH changes), with the installer's checks:
        the package's pinned SHA-256, and the Python Software Foundation signature on
        python.exe and the Python DLL. Otherwise setup stops.
      * A virtual environment is created in .venv\ and the hash-pinned development
        dependencies from requirements-dev.txt are installed into it.
      * The repository's git hooks (personal-data checks) are enabled.

.PARAMETER PythonVersion
    Python version to install. Default 3.14.10.

.PARAMETER SkipDeps
    Only install Python and create the venv; skip dependency installation.
#>
[CmdletBinding()]
param(
    [string]$PythonVersion = '3.14.10',
    [switch]$SkipDeps
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$root = Split-Path -Parent $PSScriptRoot
$pyDir = Join-Path $root '.python'
$pyExe = Join-Path $pyDir 'tools\python.exe'
$venv = Join-Path $root '.venv'
$venvPy = Join-Path $venv 'Scripts\python.exe'

# The same checked download as the installer: pinned package hash, path checks, signatures.
Import-Module (Join-Path $root 'installer\BiDoctorInstall.psm1') -Force -DisableNameChecking
[void](Install-PrivatePython -Version $PythonVersion -Destination $pyDir)
& $pyExe --version
if ($LASTEXITCODE -ne 0) { throw 'Private Python failed to start.' }

if (-not (Test-Path $venvPy)) {
    Write-Host "Creating virtual environment in $venv"
    & $pyExe -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'venv creation failed.' }
}

if (-not $SkipDeps) {
    Push-Location $root
    try {
        & $venvPy -m pip install --disable-pip-version-check --require-hashes -r requirements-dev.txt
        if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
        & $venvPy -m pip install --disable-pip-version-check --no-deps --no-build-isolation -e .
        if ($LASTEXITCODE -ne 0) { throw 'Editable install of bi-doctor failed.' }
    }
    finally { Pop-Location }
}

$git = (Get-Command git -ErrorAction SilentlyContinue).Source
if (-not $git -and (Test-Path "$env:ProgramFiles\Git\cmd\git.exe")) { $git = "$env:ProgramFiles\Git\cmd\git.exe" }
if ($git) {
    if (Test-Path (Join-Path $root '.git')) { & $git -C $root config core.hooksPath .githooks }
} else {
    Write-Warning 'git not found; enable the hooks later with: git config core.hooksPath .githooks'
}
Write-Host 'Development environment ready. Activate with: .\.venv\Scripts\Activate.ps1'
