<#
.SYNOPSIS
    CI check: the monitor's scheduled task runs as SYSTEM, uses the saved Blue Iris
    user, writes to the store, survives an upgrade and is removed cleanly.

.DESCRIPTION
      -Phase Install       creates a minimal fake Blue Iris registry entry (CI runners
                           have no Blue Iris), runs 'bidoctor monitor install --yes'
                           and waits for data from the SYSTEM task.
      -Phase AfterUpgrade  checks that the upgrade stopped the monitor cleanly and
                           started it again.
      -Phase Uninstall     runs 'bidoctor monitor uninstall' and checks it stopped.

    Run on a disposable CI machine only: Install writes to HKLM.
#>
[CmdletBinding()]
param(
    [ValidateSet('Install', 'AfterUpgrade', 'Uninstall')][string]$Phase = 'Install'
)

$ErrorActionPreference = 'Stop'
$bidoctor = Join-Path $env:ProgramFiles 'bi-doctor\bin\bidoctor.cmd'
$data = Join-Path $env:ProgramData 'bi-doctor\data'
$heartbeatFile = Join-Path $data 'monitor.heartbeat.json'
$marker = Join-Path $data 'ci-monitor-started.txt'

function Get-Heartbeat {
    if (-not (Test-Path -LiteralPath $heartbeatFile)) { return $null }
    try { return Get-Content -LiteralPath $heartbeatFile -Raw | ConvertFrom-Json } catch { return $null }
}

function Get-MonitorStatus {
    $json = & $bidoctor monitor status --json | Out-String
    return $json | ConvertFrom-Json
}

function Wait-ForSystemMonitor([double]$StartedAfter, [int]$Seconds = 240) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        $st = Get-MonitorStatus
        $hb = $st.heartbeat
        if ($st.alive -and $hb -and [double]$hb.started -gt $StartedAfter -and
            $st.store.rows.samples -gt 0) {
            return $st
        }
        Start-Sleep -Seconds 5
    }
    $st = Get-MonitorStatus
    $log = Join-Path $data 'monitor.log'
    if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 40 | Write-Host }
    $info = Get-ScheduledTaskInfo -TaskPath '\bi-doctor\' -TaskName 'Monitor' -ErrorAction SilentlyContinue
    throw "the monitor did not report data in time (status: $($st | ConvertTo-Json -Depth 6 -Compress)); task last result $($info.LastTaskResult)"
}

function Assert-RunsAsSystem($Status) {
    $hb = $Status.heartbeat
    if ($hb.account -ne 'SYSTEM') { throw "monitor runs as '$($hb.account)', expected SYSTEM" }
    if (-not $hb.collectors.PSObject.Properties['api']) {
        throw "the api collector is missing: the saved Blue Iris user was not read ($($hb.warnings -join '; '))"
    }
    Write-Host "OK: running as $($hb.account), process $($hb.pid), $($Status.store.rows.samples) minute rows"
}

switch ($Phase) {
    'Install' {
        $bi = 'HKLM:\SOFTWARE\Perspective Software\Blue Iris'
        New-Item -Path "$bi\Cameras\CI cam" -Force | Out-Null
        New-ItemProperty -Path "$bi\Cameras\CI cam" -Name shortname -Value 'cicam' -Force | Out-Null
        New-ItemProperty -Path "$bi\Cameras\CI cam" -Name ip -Value '127.0.0.1' -Force | Out-Null
        New-ItemProperty -Path "$bi\Cameras\CI cam" -Name ip_port -Value 80 -PropertyType DWord -Force | Out-Null
        New-ItemProperty -Path "$bi\Cameras\CI cam" -Name enabled -Value 1 -PropertyType DWord -Force | Out-Null
        New-Item -Path "$bi\server" -Force | Out-Null
        New-ItemProperty -Path "$bi\server" -Name enable -Value 1 -PropertyType DWord -Force | Out-Null
        New-ItemProperty -Path "$bi\server" -Name port -Value 8181 -PropertyType DWord -Force | Out-Null

        $before = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - 1
        & $bidoctor monitor install --yes
        if ($LASTEXITCODE -ne 0) { throw "monitor install failed ($LASTEXITCODE)" }

        $t = Get-ScheduledTask -TaskPath '\bi-doctor\' -TaskName 'Monitor'
        if ($t.Principal.UserId -notin @('SYSTEM', 'S-1-5-18')) { throw "task user is $($t.Principal.UserId)" }
        if ($t.Settings.Priority -ne 7) { throw "task priority is $($t.Settings.Priority), expected 7" }
        if ($t.Settings.ExecutionTimeLimit -ne 'PT0S') { throw "task has a time limit: $($t.Settings.ExecutionTimeLimit)" }
        if (@($t.Triggers).Count -ne 2) { throw "expected 2 triggers, found $(@($t.Triggers).Count)" }

        $st = Wait-ForSystemMonitor $before
        Assert-RunsAsSystem $st
        Set-Content -LiteralPath $marker -Value $st.heartbeat.started -Encoding ASCII

        & $bidoctor monitor status
        if ($LASTEXITCODE -ne 0) { throw "monitor status says it is not running ($LASTEXITCODE)" }
    }
    'AfterUpgrade' {
        $previous = [double](Get-Content -LiteralPath $marker -Raw)
        $log = Get-Content -LiteralPath (Join-Path $data 'monitor.log') -Raw
        if ($log -notmatch 'stop requested') { throw 'the upgrade did not stop the monitor cleanly' }
        $t = Get-ScheduledTask -TaskPath '\bi-doctor\' -TaskName 'Monitor'
        if ($t.State -eq 'Disabled') { throw 'the task was left disabled after the upgrade' }
        $st = Wait-ForSystemMonitor $previous
        Assert-RunsAsSystem $st
    }
    'Uninstall' {
        & $bidoctor monitor uninstall
        if ($LASTEXITCODE -ne 0) { throw "monitor uninstall failed ($LASTEXITCODE)" }
        if (Get-ScheduledTask -TaskPath '\bi-doctor\' -TaskName 'Monitor' -ErrorAction SilentlyContinue) {
            throw 'the task is still there'
        }
        $hb = Get-Heartbeat
        if (-not $hb.stopped) { throw 'the monitor did not record a clean stop' }
        if (Get-Process -Id $hb.pid -ErrorAction SilentlyContinue) { throw "process $($hb.pid) is still running" }
        Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
        Write-Host 'OK: stopped cleanly and removed'
    }
}
