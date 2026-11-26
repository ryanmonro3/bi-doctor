<#
.SYNOPSIS
    Regenerates the hash-pinned requirements files from their .in sources.

.DESCRIPTION
    pip-tools (an exact, pinned version) runs in its own virtual environment in
    .piptools\ inside the repository, so it never becomes a project dependency and
    nobody else can plant files in it. Hashes cover every published distribution of each
    pinned version, so the lock files work on any Windows machine.
#>
[CmdletBinding()]
param([string[]]$Files = @('requirements-dev'))

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$py = Join-Path $root '.python\tools\python.exe'
if (-not (Test-Path $py)) { throw 'Run scripts\dev-setup.ps1 first.' }

$tmp = Join-Path $root '.piptools'
if (-not (Test-Path (Join-Path $tmp 'Scripts\python.exe'))) {
    & $py -m venv $tmp
    & (Join-Path $tmp 'Scripts\python.exe') -m pip install --disable-pip-version-check -q 'pip-tools==7.7.0'
}
$tpy = Join-Path $tmp 'Scripts\python.exe'

Push-Location $root
try {
    foreach ($f in $Files) {
        & $tpy -m piptools compile --quiet --generate-hashes --allow-unsafe --strip-extras `
            --no-emit-index-url --output-file "$f.txt" "$f.in"
        if ($LASTEXITCODE -ne 0) { throw "pip-compile failed for $f.in" }
    }
}
finally { Pop-Location }
