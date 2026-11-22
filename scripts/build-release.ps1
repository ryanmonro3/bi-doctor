<#
.SYNOPSIS
    Builds the release folder, zip and SHA256SUMS in dist\.

.DESCRIPTION
    dist\bi-doctor-<version>\ contains install.cmd, install.ps1, uninstall.*,
    the installer module, requirements.txt, the bi-doctor wheel, README and
    LICENSE. The zip is scanned for personal data before the script finishes.

.PARAMETER Python
    Python used to build the wheel (needs setuptools). Default: .venv.
#>
[CmdletBinding()]
param([string]$Python)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (-not $Python) { $Python = Join-Path $root '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $Python)) { $Python = 'python' }

Push-Location $root
try {
    # Single quotes inside: Windows PowerShell 5.1 drops embedded double quotes for native commands.
    $version = (& $Python -c "import sys; sys.path.insert(0, 'src'); import bidoctor; print(bidoctor.__version__)").Trim()
    $dist = Join-Path $root 'dist'
    $name = "bi-doctor-$version"
    $folder = Join-Path $dist $name
    if (Test-Path -LiteralPath $dist) { Remove-Item -LiteralPath $dist -Recurse -Force }
    New-Item -ItemType Directory -Path $folder -Force | Out-Null

    # Which build this is (shown by 'bidoctor --version'): short commit ID, whether
    # there were uncommitted changes, build time. Only written for the wheel.
    $buildFile = Join-Path $root 'src\bidoctor\build.json'
    $commit = $null; $dirty = $false
    if (Get-Command git -ErrorAction SilentlyContinue) {
        $commit = (git rev-parse --short=7 HEAD 2>$null)
        $dirty = [bool](git status --porcelain 2>$null)  # ignored files do not count
    }
    $build = [ordered]@{ commit = $commit; dirty = $dirty; built = (Get-Date).ToUniversalTime().ToString('o') }
    [IO.File]::WriteAllText($buildFile, ($build | ConvertTo-Json -Compress))
    try {
        & $Python -m pip wheel --disable-pip-version-check --no-deps --no-build-isolation --quiet -w $folder .
        if ($LASTEXITCODE -ne 0) { throw 'Building the wheel failed.' }
    }
    finally { Remove-Item -LiteralPath $buildFile -Force -ErrorAction SilentlyContinue }
    Get-ChildItem -LiteralPath $root -Directory -Filter '*.egg-info' -Recurse -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    if (Test-Path build) { Remove-Item build -Recurse -Force }

    foreach ($f in 'install.cmd', 'install.ps1', 'uninstall.cmd', 'uninstall.ps1', 'BiDoctorInstall.psm1') {
        Copy-Item -LiteralPath (Join-Path 'installer' $f) -Destination $folder
    }
    foreach ($f in 'requirements.txt', 'README.md', 'LICENSE', 'CHANGELOG.md') {
        Copy-Item -LiteralPath $f -Destination $folder
    }

    $zip = Join-Path $dist "$name.zip"
    Compress-Archive -Path $folder -DestinationPath $zip -CompressionLevel Optimal
    $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLowerInvariant()
    Set-Content -LiteralPath (Join-Path $dist 'SHA256SUMS') -Value "$hash  $name.zip" -Encoding ASCII

    & $Python tools\pii_scan.py --zip $zip
    if ($LASTEXITCODE -ne 0) { throw 'The release zip contains possible personal data. See above.' }
    Write-Host "Built $zip"
    Write-Host "SHA256 $hash"
}
finally { Pop-Location }
