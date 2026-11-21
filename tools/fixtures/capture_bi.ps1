<#
.SYNOPSIS
    Captures raw material for test fixtures from a real Blue Iris PC (read-only).

.DESCRIPTION
    For contributors who want to add test data from their own installation.
    Writes, to -OutDir (default: %TEMP%\bidoctor-capture):
      registry.json   the Blue Iris registry tree. Values whose names look like
                      credentials are DROPPED here, at the source, and the
                      Registration and server\users keys are skipped. Binary
                      values are reduced to their length.
      log-sample.txt  a sample of Blue Iris log lines
      events.xml      recent BlueIris.exe crash events and related system events
      version.json    Blue Iris version and service details

    The output still contains personal data (names, IP addresses, emails,
    usernames). Run tools\fixtures\sanitize.py on it before anything is
    committed; never commit the raw capture.
#>
[CmdletBinding()]
param([string]$OutDir = (Join-Path $env:TEMP 'bidoctor-capture'), [int]$LogLines = 4000)

$ErrorActionPreference = 'Stop'
$root = 'HKLM:\SOFTWARE\Perspective Software\Blue Iris'
# Keep in sync with bidoctor.discovery.redact.
$secretPattern = 'pass|pwd|(^|_)pw|pw$|secret|token|auth(?!enticate)|_api$|key'
$notSecret = @('accel_key', 'keyrate', 'wm_keyframes', 'keyframes')
$skipKeys = @('Registration', 'users')

New-Item -ItemType Directory -Path $OutDir -Force | Out-Null

function Convert-Key([Microsoft.Win32.RegistryKey]$Key) {
    $values = [ordered]@{}
    foreach ($name in $Key.GetValueNames()) {
        $lower = $name.ToLowerInvariant()
        if (($lower -match $secretPattern) -and ($lower -notin $notSecret)) { continue }
        $kind = $Key.GetValueKind($name)
        $v = $Key.GetValue($name, $null, 'DoNotExpandEnvironmentNames')
        switch ($kind) {
            'Binary' { $values[$name] = [ordered]@{ '$binary' = @($v).Count } }
            'MultiString' { $values[$name] = @($v) }
            default { $values[$name] = $v }
        }
    }
    $keys = [ordered]@{}
    foreach ($sub in $Key.GetSubKeyNames()) {
        if ($sub -in $skipKeys) { continue }
        $child = $Key.OpenSubKey($sub)
        try { $keys[$sub] = Convert-Key $child } finally { $child.Close() }
    }
    return [ordered]@{ values = $values; keys = $keys }
}

$base = [Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine', 'Registry64')
$bi = $base.OpenSubKey('SOFTWARE\Perspective Software\Blue Iris')
if (-not $bi) { throw "Blue Iris registry key not found: $root" }
try { Convert-Key $bi | ConvertTo-Json -Depth 40 | Set-Content -LiteralPath (Join-Path $OutDir 'registry.json') -Encoding UTF8 }
finally { $bi.Close(); $base.Close() }

# Version and service.
$svc = Get-CimInstance Win32_Service | Where-Object { $_.PathName -match 'BlueIris\.exe' } | Select-Object -First 1
$exe = if ($svc) { ($svc.PathName -replace '^"([^"]+)".*$', '$1') } else { 'C:\Program Files\Blue Iris\BlueIris.exe' }
$ver = if (Test-Path -LiteralPath $exe) { (Get-Item -LiteralPath $exe).VersionInfo.FileVersion } else { $null }
[ordered]@{
    exe          = $exe
    file_version = $ver
    service      = if ($svc) { [ordered]@{ name = $svc.Name; state = $svc.State; start = $svc.StartMode } } else { $null }
} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $OutDir 'version.json') -Encoding UTF8

# Log sample: the file header, every restart/version/delete line and an even spread of the rest.
$opt = Get-ItemProperty -LiteralPath "$root\Options" -ErrorAction SilentlyContinue
$logDir = if ($opt -and $opt.LogPath) { Split-Path -Parent $opt.LogPath } else { 'C:\BlueIris\log' }
$log = Get-ChildItem -LiteralPath $logDir -Filter '*.txt' -File | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($log) {
    $lines = Get-Content -LiteralPath $log.FullName
    $important = $lines | Where-Object { $_ -match 'Restarted after|now available|Security|Delete:|Signal:|AI:|Trigger:|Login|Started OK' }
    $step = [Math]::Max(1, [int]($lines.Count / $LogLines))
    $spread = for ($i = 0; $i -lt $lines.Count; $i += $step) { $lines[$i] }
    $sample = @($lines | Select-Object -First 30) + @($important | Select-Object -Last $LogLines) + @($spread)
    $sample | Select-Object -Unique | Set-Content -LiteralPath (Join-Path $OutDir 'log-sample.txt') -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $OutDir 'log-name.txt') -Value $log.Name
}

# Events: BlueIris.exe application errors and the related system events.
$xml = New-Object System.Text.StringBuilder
[void]$xml.AppendLine('<Events>')
$queries = @(
    @('Application', "*[System[(EventID=1000 or EventID=1001 or EventID=1002)]] and *[EventData[Data='BlueIris.exe']]", 60),
    @('System', '*[System[Provider[@Name=''Service Control Manager''] and (EventID=7031 or EventID=7034)]]', 60),
    @('System', '*[System[(EventID=41 or EventID=1074 or EventID=6005 or EventID=6006 or EventID=6008)]]', 60),
    @('System', '*[System[Provider[@Name=''Microsoft-Windows-Resource-Exhaustion-Detector'']]]', 10)
)
foreach ($q in $queries) {
    $out = & wevtutil.exe qe $q[0] /q:$($q[1]) /c:$($q[2]) /rd:true /f:xml 2>$null
    if ($out) { [void]$xml.AppendLine(($out -join "`n")) }
}
[void]$xml.AppendLine('</Events>')
Set-Content -LiteralPath (Join-Path $OutDir 'events.xml') -Value $xml.ToString() -Encoding UTF8

Write-Host "Captured to $OutDir (contains personal data; sanitize before sharing)"
