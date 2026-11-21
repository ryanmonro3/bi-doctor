<#
.SYNOPSIS
    CI check: a Blue Iris password saved by an administrator can be read by SYSTEM.

.DESCRIPTION
    The 0.2 monitor runs as SYSTEM from a scheduled task, while users save the
    password from an elevated window under their own account. DPAPI machine scope
    must make the saved password readable by both. This script:

      -Phase Save    saves a random password as the current (admin) user and
                     checks that a scheduled task running as SYSTEM reads it back.
      -Phase Verify  checks the saved password still loads (run after an upgrade).

    The password is random per run and never printed. Only its SHA-256 is compared.
    Requires an installed bi-doctor and administrator rights.
#>
[CmdletBinding()]
param(
    [ValidateSet('Save', 'Verify')][string]$Phase = 'Save'
)

$ErrorActionPreference = 'Stop'
$py = Join-Path $env:ProgramFiles 'bi-doctor\venv\Scripts\python.exe'
$data = Join-Path $env:ProgramData 'bi-doctor\data'
$hashFile = Join-Path $data 'ci-credential-hash.txt'
$user = 'ci-viewer'

function Get-Sha256([string]$Text) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { (($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text)) | ForEach-Object { $_.ToString('x2') }) -join '') }
    finally { $sha.Dispose() }
}

$reader = @'
import ctypes, hashlib, pathlib, sys
from bidoctor.core import secrets
out = pathlib.Path(sys.argv[1])
buf = ctypes.create_unicode_buffer(256)
size = ctypes.c_uint32(256)
ctypes.windll.advapi32.GetUserNameW(buf, ctypes.byref(size))
try:
    c = secrets.load()
    line = f"{buf.value}|{c.username}|{hashlib.sha256(c.password.encode()).hexdigest()}"
except Exception as exc:
    line = f"{buf.value}|ERROR|{type(exc).__name__}: {exc}"
out.write_text(line, encoding="utf-8")
'@

function Read-AsCurrentUser {
    $script = Join-Path $data 'ci_reader.py'
    $out = Join-Path $data 'ci_reader_user.txt'
    Set-Content -LiteralPath $script -Value $reader -Encoding ASCII
    & $py $script $out
    if ($LASTEXITCODE -ne 0) { throw 'reader failed' }
    $line = Get-Content -LiteralPath $out -Raw
    Remove-Item -LiteralPath $script, $out -Force
    return $line
}

function Read-AsSystem {
    $script = Join-Path $data 'ci_reader.py'
    $out = Join-Path $data 'ci_reader_system.txt'
    $task = 'bi-doctor-ci-credentials'
    Set-Content -LiteralPath $script -Value $reader -Encoding ASCII
    if (Test-Path -LiteralPath $out) { Remove-Item -LiteralPath $out -Force }
    $action = New-ScheduledTaskAction -Execute "`"$py`"" -Argument "`"$script`" `"$out`""
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
    try {
        Start-ScheduledTask -TaskName $task
        $deadline = (Get-Date).AddSeconds(90)
        while (-not (Test-Path -LiteralPath $out) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 2 }
        if (-not (Test-Path -LiteralPath $out)) {
            $info = Get-ScheduledTaskInfo -TaskName $task
            throw "SYSTEM task produced no output (last result $($info.LastTaskResult))"
        }
        Start-Sleep -Milliseconds 500  # let the writer close the file
        return (Get-Content -LiteralPath $out -Raw)
    }
    finally {
        Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $script, $out -Force -ErrorAction SilentlyContinue
    }
}

function Assert-Line([string]$Line, [string]$ExpectUser, [string]$Hash) {
    $parts = $Line.Trim() -split '\|', 3
    if ($parts[1] -eq 'ERROR') { throw "credentials could not be read as $($parts[0]): $($parts[2])" }
    if ($ExpectUser -and $parts[0] -ne $ExpectUser) { throw "ran as '$($parts[0])', expected '$ExpectUser'" }
    if ($parts[1] -ne $user) { throw "wrong user name read back: '$($parts[1])'" }
    if ($parts[2] -ne $Hash) { throw 'password read back does not match' }
    Write-Host "OK: read as $($parts[0])"
}

if ($Phase -eq 'Save') {
    $password = [guid]::NewGuid().ToString() + [guid]::NewGuid().ToString()
    $hash = Get-Sha256 $password
    $env:BD_CI_PW = $password
    try {
        & $py -c "import os; from bidoctor.core import secrets; secrets.save(secrets.Credentials('$user', os.environ['BD_CI_PW']))"
        if ($LASTEXITCODE -ne 0) { throw 'saving credentials failed' }
    }
    finally { Remove-Item Env:BD_CI_PW -ErrorAction SilentlyContinue }
    Set-Content -LiteralPath $hashFile -Value $hash -Encoding ASCII

    $blob = Join-Path $env:ProgramData 'bi-doctor\secret\bi-credentials.bin'
    if (-not (Test-Path -LiteralPath $blob)) { throw 'credential file not created' }
    $bytes = [IO.File]::ReadAllBytes($blob)
    foreach ($enc in [Text.Encoding]::ASCII, [Text.Encoding]::Unicode) {
        if ($enc.GetString($bytes).Contains($password)) { throw 'password stored in clear text' }
    }
    Assert-Line (Read-AsCurrentUser) $null $hash
    Assert-Line (Read-AsSystem) 'SYSTEM' $hash
}
else {
    if (-not (Test-Path -LiteralPath $hashFile)) { throw 'run -Phase Save first' }
    $hash = (Get-Content -LiteralPath $hashFile -Raw).Trim()
    Assert-Line (Read-AsCurrentUser) $null $hash
    Assert-Line (Read-AsSystem) 'SYSTEM' $hash
}
