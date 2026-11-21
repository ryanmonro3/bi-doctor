<#
.SYNOPSIS
    Sets up a private development environment for bi-doctor.

.DESCRIPTION
    Nothing is installed system-wide:
      * Python is unpacked from the official python.org NuGet package into .python\
        (no installer, no registry entries, no PATH changes). The Authenticode signature
        of python.exe and the Python DLL must be valid and issued to the
        Python Software Foundation, otherwise setup stops.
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

function Assert-PsfSignature {
    param([Parameter(Mandatory)][string]$Path)
    $sig = Get-AuthenticodeSignature -FilePath $Path
    if ($sig.Status -ne 'Valid') {
        throw "Authenticode signature on '$Path' is not valid (status: $($sig.Status))."
    }
    if ($sig.SignerCertificate.Subject -notmatch 'O="?Python Software Foundation') {
        throw "Unexpected signer on '$Path': $($sig.SignerCertificate.Subject)"
    }
}

if (-not (Test-Path $pyExe)) {
    $tmp = Join-Path ([IO.Path]::GetTempPath()) "bidoctor-python-$PythonVersion"
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null

    $pkg = Join-Path $tmp "python.$PythonVersion.zip"
    $url = "https://api.nuget.org/v3-flatcontainer/python/$PythonVersion/python.$PythonVersion.nupkg"
    Write-Host "Downloading Python $PythonVersion from $url"
    Invoke-WebRequest -Uri $url -OutFile $pkg -UseBasicParsing

    $extract = Join-Path $tmp 'extract'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($pkg, $extract)

    $tools = Join-Path $extract 'tools'
    $dllName = 'python{0}{1}.dll' -f ($PythonVersion.Split('.')[0..1])
    foreach ($f in @('python.exe', $dllName)) {
        Assert-PsfSignature -Path (Join-Path $tools $f)
    }
    Write-Host 'Signature check passed (Python Software Foundation).'

    if (Test-Path $pyDir) { Remove-Item -Recurse -Force $pyDir }
    Move-Item -Path $extract -Destination $pyDir
    Remove-Item -Recurse -Force $tmp
}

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
